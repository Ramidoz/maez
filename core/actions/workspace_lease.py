"""Owner-scoped file lease candidate. No model, motivation, S6 or synthetic S7.

LIVE enrollment consumes an authentic action-bound S7 grant exactly once. Later
file uses inspect a durable lease under the same lock as the effect. TEST_ONLY
state is rejected by the default production store and request binding.
"""
import contextvars
from contextlib import contextmanager
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import re
import stat
import secrets
import time

POLICY={'days':30,'files':50,'file_bytes':65536,'total_bytes':1048576,'operations':['create','read','edit'],'delete':False}
POLICY_HASH=hashlib.sha256(json.dumps(POLICY,sort_keys=True,separators=(',',':')).encode()).hexdigest()
_RESERVE=131072  # two <=60KiB metadata copies + pending/lock; conservative payload cap
_CONTEXT=contextvars.ContextVar('maez_workspace_request',default=None)
class Refused(PermissionError):pass
class Interrupted(RuntimeError):pass

def current_scope():return _CONTEXT.get()
@contextmanager
def request_scope(*,inspection=None,store=None,workspace_status="UNKNOWN"):
    if store is not None and (type(store) is not Store or store.origin!='LIVE'):
        raise Refused('production request requires LIVE store')
    token=_CONTEXT.set({'inspection':inspection,'store':store,'workspace_status':workspace_status})
    try:yield
    finally:_CONTEXT.reset(token)

def _json(value):return (json.dumps(value,sort_keys=True,separators=(',',':'))+'\n').encode()
def _hash(data):return hashlib.sha256(data).hexdigest()
def _name(name):
    if not isinstance(name,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,64}\.txt',name):raise Refused('flat non-executable .txt name required')
def _fd(root):
    p=Path(root)
    if not p.is_absolute() or '..' in p.parts or any(x.is_symlink() for x in (p,*p.parents)):raise Refused('absolute stable non-symlink root required')
    return os.open(p,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC)
def _read(fd,name,cap=65536):
    f=os.open(name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK|os.O_CLOEXEC,dir_fd=fd)
    try:
        s=os.fstat(f)
        if not stat.S_ISREG(s.st_mode) or s.st_nlink!=1 or s.st_mode&0o111 or s.st_size>cap or s.st_uid!=os.getuid():raise Refused('not owned bounded non-executable single-link regular file')
        with os.fdopen(f,'rb',closefd=False) as stream:data=stream.read(cap+1)
        if len(data)>cap:raise Refused('grew beyond cap')
        return data
    finally:os.close(f)
def _new(fd,name,data):
    f=os.open(name,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW|os.O_CLOEXEC,0o600,dir_fd=fd)
    try:
        with os.fdopen(f,'wb',closefd=False) as stream:stream.write(data);stream.flush();os.fsync(f)
    finally:os.close(f)
    os.fsync(fd)
def _exists(fd,name):
    try:os.stat(name,dir_fd=fd,follow_symlinks=False);return True
    except FileNotFoundError:return False

class Store:
    def __init__(self,root,identity,*,expected_origin='LIVE'):
        self.root=Path(root);self.identity=tuple(identity);self.origin=expected_origin
        if self.origin not in ('LIVE','TEST_ONLY'):raise Refused('unknown origin')
        f=self._root();os.close(f)
    def _root(self):
        f=_fd(self.root);s=os.fstat(f)
        if (s.st_dev,s.st_ino)!=self.identity or s.st_uid!=os.getuid() or stat.S_IMODE(s.st_mode)!=0o700:
            os.close(f);raise Refused('root identity/ownership/mode changed')
        return f
    @contextmanager
    def _locked(self,*,allow_disabled=False,allow_pending=False):
        root=self._root();control=lock=versions=None
        try:
            control=os.open('.control',os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=root)
            lock=os.open('lock',os.O_RDWR|os.O_NOFOLLOW,dir_fd=control)
            if os.fstat(lock).st_nlink!=1:raise Refused('aliased lock')
            try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError as e:raise Refused('BUSY: no overlapping effect') from e
            if _exists(control,'disabled') and not allow_disabled:raise Refused('OWNER_DISABLED: no further workspace use')
            if _exists(control,'pending.json') and not allow_pending:raise Refused('RECOVERY_REQUIRED: interrupted transaction')
            versions=os.open('versions',os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=control)
            yield root,control,versions
        except OSError as e:
            if isinstance(e,Refused):raise
            raise Refused('workspace unavailable or unsafe') from e
        finally:
            for f in (versions,lock,control,root):
                if f is not None:os.close(f)
    def _state(self,c):
        state=json.loads(_read(c,'state.json',61440))
        if state.get('schema')!='workspace_lease.v1' or state.get('origin')!=self.origin or state.get('policy_sha256')!=POLICY_HASH or tuple(state.get('identity',()))!=self.identity or state.get('uid')!=os.getuid():raise Refused('lease binding mismatch')
        return state
    def _inventory(self,r,c,v,s):
        if set(os.listdir(r))!=set(s['files'])|{'.control'}:raise Refused('unowned workspace entry')
        if set(os.listdir(c))!={'state.json','lock','versions'}:raise Refused('unresolved control entry')
        if set(os.listdir(v))!=set(s['versions']):raise Refused('history inventory mismatch')
        total=0
        for fd,items in ((r,s['files']),(v,s['versions'])):
            for name,record in items.items():
                if fd==r:_name(name)
                elif not re.fullmatch(r'[0-9]+-[A-Za-z0-9_-]+\.txt',name):raise Refused('invalid history name')
                b=_read(fd,name);b.decode('utf-8');total+=len(b)
                if _hash(b)!=record['sha256'] or len(b)!=record['bytes']:raise Refused('unrecorded content change')
        return total
    def _commit(self,c,state):
        data=_json(state)
        if len(data)>61440:raise Refused('metadata retention cap; no history deletion')
        _new(c,'state.next',data);os.replace('state.next','state.json',src_dir_fd=c,dst_dir_fd=c);os.fsync(c)
    def execute(self,operation,name,content='',*,now=None,lease_id,revision,expected_sha=None,execution_root=None):
        if self.origin=='LIVE':self._production_location()
        execution_root=execution_root or secrets.token_hex(16)
        now=time.time() if now is None else now
        if type(now) not in (int,float) or not math.isfinite(now):raise Refused('invalid clock')
        _name(name)
        if operation not in POLICY['operations']:raise Refused('operation excluded')
        if not isinstance(content,str) or '\x00' in content:raise Refused('text required')
        data=content.encode('utf-8')
        if len(data)>POLICY['file_bytes']:raise Refused('per-file quota')
        with self._locked() as (r,c,v):
            s=self._state(c)
            if s['revoked'] is not False or s['lease_id']!=lease_id or type(revision) is not int or revision!=s['revision']:raise Refused('revoked or stale lease')
            if not s['issued_at']<=now<s['expires_at'] or now<s['last_time'] or s['expires_at']-s['issued_at']!=30*86400:raise Refused('expired or clock rollback')
            total=self._inventory(r,c,v,s);present=name in s['files']
            if operation=='create' and present or operation!='create' and not present:raise Refused('ownership/precondition mismatch')
            if operation=='create' and len(s['files'])>=50:raise Refused('file-count quota')
            old=s['files'].get(name);pre=old['sha256'] if old else None
            if operation=='edit' and (not expected_sha or expected_sha!=pre):raise Refused('stale edit base')
            s['last_time']=now;s['sequence']+=1;prior=None
            if operation=='read':
                text=_read(r,name).decode('utf-8');self._commit(c,s)
                return {'operation':'read','name':name,'text':text,'post_sha256':pre,'lease_id':lease_id,'revision':revision,'sequence':s['sequence'],'origin':self.origin}
            # Old current is moved to history. Retained bytes count against total.
            if total+len(data)+_RESERVE>POLICY['total_bytes']:raise Refused('total quota including retained versions')
            if operation=='edit':
                prior=f"{s['sequence']}-{name}";s['versions'][prior]=old
            s['files'][name]={'sha256':_hash(data),'bytes':len(data),'execution_root':execution_root}
            s['last_effect']={'execution_root':execution_root,'operation':operation,'name':name,'pre_sha256':pre,'post_sha256':_hash(data),'prior_version':prior}
            if len(_json(s))>61440:raise Refused('metadata retention cap')
            _new(c,'pending.json',_json({'sequence':s['sequence'],'operation':operation,'name':name,'pre_sha256':pre,'post_sha256':_hash(data)}))
            try:
                _new(r,'.workspace-next',data)
                if prior is not None:os.rename(name,prior,src_dir_fd=r,dst_dir_fd=v);os.fsync(v)
                # Root is exclusive/cooperative; no hostile same-UID namespace claim.
                os.rename('.workspace-next',name,src_dir_fd=r,dst_dir_fd=r);os.fsync(r)
                self._commit(c,s)
                os.unlink('pending.json',dir_fd=c);os.fsync(c)
            except BaseException as e:raise Interrupted('effect may be partial; pending preserved, no retry') from e
            return {'operation':operation,'name':name,'pre_sha256':pre,'post_sha256':_hash(data),'prior_version':prior,'lease_id':lease_id,'revision':revision,'sequence':s['sequence'],'origin':self.origin}
    def disable_owner_local(self):
        """Revoke-only local-OS-owner operation; never a model tool or a grant.

        Holds the same effect lock. A running effect may finish before this
        acquires it; BUSY is NOT a successful revocation acknowledgement.
        Pending recovery does not prevent protection from being raised. No
        re-enable/reset is provided. OS UID is not proof of human presence.
        """
        with self._locked(allow_disabled=True,allow_pending=True) as (_,c,__):
            if not _exists(c,'disabled'):
                _new(c,'disabled',_json({'schema':'workspace_disable.v1','uid':os.getuid(),
                    'at':time.time(),'root_identity':list(self.identity),
                    'authority':'LOCAL_OS_OWNER_REDUCTION_ONLY_NOT_S7'}))
            return {'disabled':True,'root_identity':list(self.identity),'new_authority':False}

    def describe(self):
        with self._locked(allow_disabled=True,allow_pending=True) as (r,c,v):
            if _exists(c,'disabled'):
                return {'disabled':True,'authority_at_use':'refused until separately approved recovery; no re-enable API'}
            if _exists(c,'pending.json'):
                return {'available':False,'reason':'RECOVERY_REQUIRED','authority_at_use':'refused'}
            s=self._state(c)
            return {'lease_id':s['lease_id'],'revision':s['revision'],'expires_at':s['expires_at'],
                    'revoked':s['revoked'],'origin':s['origin'],'policy':dict(POLICY),
                    'authority_at_use':'rechecked; this snapshot is not authorization'}
    def _production_location(self):
        # Host-selected workspace must not be a repository/private-state subtree.
        if self.root.is_relative_to(Path('/home/rohit/maez')) or any(
            part.casefold() in {'.ssh','.aws','.config','.local','.paseo','memory','config','logs','browser','browsers'}
            for part in self.root.parts):raise Refused('LIVE workspace in protected/repository scope')
        if any((parent/'.git').exists() for parent in (self.root,*self.root.parents)):
            raise Refused('LIVE workspace inside repository')
    def enroll(self,proof,params,*,now=None,authorization_params=None):
        if self.origin!='LIVE':raise Refused('TEST_ONLY cannot enroll')
        if type(proof).__module__!='core.governance.operator_user_boundary':raise Refused('genuine S7 grant required')
        from core.governance import operator_user_boundary as s7
        if params!={'workspace_id':'personal','policy_sha256':POLICY_HASH,'root':str(self.root),'root_identity':list(self.identity)}:raise Refused('policy binding mismatch')
        auth_params=authorization_binding(params,authorization_params)
        self._production_location()
        now=time.time() if now is None else now
        r=self._root()
        try:
            if os.listdir(r):raise Refused('enrollment requires empty dedicated root; no renewal')
            if not s7.consume_execution_grant_for_action(proof,action='workspace_lease_create',params=auth_params):raise Refused('S7 authorization refused')
            # No recovery retry with a spent proof. Partial enrollment remains blocked.
            try:
                os.mkdir('.control',mode=0o700,dir_fd=r);c=os.open('.control',os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=r)
                try:
                    os.mkdir('versions',mode=0o700,dir_fd=c);_new(c,'lock',b'')
                    state={'schema':'workspace_lease.v1','origin':'LIVE','policy_sha256':POLICY_HASH,'lease_id':proof.artifact_id,'revision':1,'issued_at':now,'expires_at':now+30*86400,'last_time':now,'revoked':False,'identity':list(self.identity),'uid':os.getuid(),'files':{},'versions':{},'sequence':0,'enrollment_proof':{'artifact_id':proof.artifact_id,'request_id':proof.request_id,'action_params_hash':proof.action_params_hash},'used_proofs':[proof.artifact_id]}
                    _new(c,'state.json',_json(state));os.fsync(r)
                finally:os.close(c)
                return {'lease_id':state['lease_id'],'revision':1,'expires_at':state['expires_at'],'origin':'LIVE'}
            except BaseException as e:raise Interrupted('enrollment interrupted after genuine grant consumption; no retry') from e
        finally:os.close(r)
    def revoke(self,proof,params,*,authorization_params=None):
        if self.origin!='LIVE' or type(proof).__module__!='core.governance.operator_user_boundary':raise Refused('genuine owner authority required')
        from core.governance import operator_user_boundary as s7
        auth_params=authorization_binding(params,authorization_params)
        with self._locked() as (r,c,v):
            s=self._state(c)
            if params!={'lease_id':s['lease_id'],'root':str(self.root),'root_identity':list(self.identity),'policy_sha256':POLICY_HASH} or proof.artifact_id in s['used_proofs']:raise Refused('revocation binding/replay')
            if not s7.consume_execution_grant_for_action(proof,action='workspace_lease_revoke',params=auth_params):raise Refused('S7 refused')
            s['revoked']=True;s['revision']+=1;s['used_proofs'].append(proof.artifact_id)
            try:self._commit(c,s)
            except BaseException as e:raise Interrupted('revocation commit uncertain; no retry') from e
            return {'revoked':True,'lease_id':s['lease_id'],'revision':s['revision']}

def authorization_binding(params,authorization_params):
    # S7 consumes the ENTIRE signed mapping; only the exact primitive projection
    # controls the filesystem. Extra signed card metadata is not a permission.
    if not isinstance(authorization_params,dict) or any(
            k not in authorization_params or authorization_params[k]!=v for k,v in params.items()):
        raise Refused('primitive differs from full S7 authorization parameters')
    return dict(authorization_params)


def valid_file_params(params):
    if not isinstance(params,dict) or set(params)-{'operation','name','content','lease_id','revision','expected_sha'}:return False
    if not {'operation','name','lease_id','revision'}<=set(params):return False
    try:_name(params['name'])
    except (Refused,TypeError):return False
    return (params['operation'] in POLICY['operations'] and isinstance(params['lease_id'],str)
            and bool(params['lease_id']) and type(params['revision']) is int and params['revision']>0
            and (params['operation']=='read' or isinstance(params.get('content'),str)))

def dispatch(engine,action,params,reasoning,tier,action_id='',proof=None,authority_error=None,authorization_params=None,
             *,predicted_by=None,shadow_frame=None):
    """Called only for exact new actions; normal ActionEngine path unchanged."""
    from core.actions.action_engine import ActionResult
    from core.actions.execution_identity import new_root_id
    start=time.time();root=action_id or new_root_id();started=False;output='';transition=None
    try:
        if authority_error is not None:raise Refused(authority_error)
        context=current_scope()
        if not context:raise Refused('host request context absent')
        store=context['store']
        if action=='self_inspect':
            scope=context['inspection']
            if scope is None:raise Refused('safe inspection absent')
            from core.actions.action_engine import SCOPED_ACTIONS
            if set(params) - set(SCOPED_ACTIONS[action]["params"]):
                raise Refused("closed inspection request")
            op=params.get('operation')
            if op=='status':
                output=json.dumps({'source_roots':[str(x) for x in scope.roots], 'health':'NOT_OBSERVED', 'workspace':workspace_status(store), 'binding_status':context.get('workspace_status','UNKNOWN'), 'interpretation':None},sort_keys=True)
            elif op=='read':
                from core.actions.action_engine import file_window_view
                window = {k: v for k, v in params.items() if k not in ("operation", "path")}
                if "start_line" not in window:
                    window.setdefault("limit", 1000)
                output = file_window_view(scope.read_text(params["path"]), **window)
            elif op == "search":
                options = {k: v for k, v in params.items() if k not in ("operation", "path", "pattern")}
                output = scope.search(params.get("pattern", "*"), params["path"], **options)
            else:raise Refused('no argv/journal/env or live sensor')
            started=True
        else:
            if store is None or store.origin!='LIVE':raise Refused('LIVE owner-bound store absent')
            if action=='workspace_lease_create':result=store.enroll(proof,params,authorization_params=authorization_params)
            elif action=='workspace_lease_revoke':result=store.revoke(proof,params,authorization_params=authorization_params)
            elif action=='workspace_file':
                if not valid_file_params(params):raise Refused('closed workspace request; no caller clock or root')
                result=store.execute(**params,execution_root=root)
            else:raise Refused('closed action set')
            started=True;output=json.dumps(result,sort_keys=True);transition=result
        success=True;status='success';decision='permitted';phase='';reason=''
    except PermissionError as e:
        success=False;status='authority_refused';decision='refused';phase='authority';reason=str(e)
    except Exception as e:
        success=False;started=started or isinstance(e,Interrupted);status='runtime_error' if started else 'input_error';decision='permitted' if started else 'unknown';phase='runtime' if started else 'dispatch';reason=str(e)
    engine._receipt(root,action,params,tier,start,predicted_by=predicted_by,shadow_frame=shadow_frame,
                    authority_decision=decision,execution_started=started,execution_completed=success,result_status=status,
                    failure_phase=phase,failure_reason=reason,output=output,state_transition=transition)
    return ActionResult(action,tier,success,output=output,error=reason,duration=time.time()-start,execution_root_id=root,authority_decision=decision,execution_started=started,execution_completed=success,result_status=status,failure_phase=phase,failure_reason=reason)


def workspace_status(store):
    if store is None:return {'status':'UNAVAILABLE_OR_UNSELECTED'}
    try:return store.describe()
    except (OSError,ValueError,Refused):return {'status':'UNAVAILABLE_OR_UNENROLLED'}


def default_inspection():
    from core.actions.inspection_scope import InspectionScope
    from core.infra import paths
    roots = [paths.core_dir(), paths.daemon_dir(), paths.home() / 'scripts', paths.skills_dir()]
    manual = paths.docs_dir() / 'maez_manual'
    if manual.is_dir():
        roots.append(manual)  # Decision 19. InspectionScope still checks every ancestor.
    # This deployment binding contains the owner's managed-channel identifiers.
    return InspectionScope(roots, excluded=(paths.core_dir() / "actions/workspace_host.py",))

def readable_scope():
    return (current_scope() or {}).get('inspection') or default_inspection()

def safe_service_status(target):
    # Existing collector remains callable by separately authorized operators.
    # The model action edge never imports argv/journal/local HTTP collectors.
    from core.actions.runtime_observe import observe_service_status
    observed=observe_service_status(target).to_dict()
    allowed={'queried','active_state','sub_state','main_pid','restart_count','last_exit_status','result'}
    scopes={}
    for name,row in observed.get('facts',{}).get('scopes',{}).items():
        scopes[name]={k:v for k,v in row.items() if k in allowed and type(v) in (str,int,bool)}
        if 'error' in row:scopes[name]['status']='UNAVAILABLE' # no raw stderr
    return json.dumps({'operation':'service_status','target':observed.get('target'),
        'observation_kind':'OBSERVED_TECHNICAL_METADATA','scopes':scopes},sort_keys=True)
