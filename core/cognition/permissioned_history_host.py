"""Explicit owner-operated snapshot session; no autoload, UI or current grant.

Only a future trusted host launcher calls bind(). A model nomination cannot
invoke this module. Same-UID operator attribution is not human authentication.
No source bytes/stat on bind; first source access is in history.read after quota.
"""
import hashlib,json,os,stat,time
from pathlib import Path
from core.cognition import permissioned_history as history

class SnapshotSession:
    def __init__(self, *, descriptor, state_directory):
        d=json.loads(json.dumps(descriptor))
        required={'schema','approved_lookup_and_local_disclosure','owner_reference','snapshot_path','source_id','snapshot_sha256','projection_sha256','identity','window','rows','issued_at','expires_at','retention','max_queries','max_deliveries'}
        if set(d)!=required or d['schema']!='recorded_ram_snapshot_scope.v1' or d['approved_lookup_and_local_disclosure'] is not True:
            raise history.Refused('HOST_SCOPE_REQUIRED')
        if not history.valid_source_id(d['source_id']):raise history.Refused('SOURCE_ID_TOKEN')
        now=time.time()
        if (not isinstance(d['owner_reference'],str) or not d['owner_reference'] or d['max_queries']!=1 or d['max_deliveries']!=1
            or not 0<=now-d['issued_at']<=120 or not now<d['expires_at']<=d['issued_at']+900
            or len(d['window'])!=2 or d['window'][1]-d['window'][0]!=300
            or type(d['rows']) is not int or not 1<=d['rows']<=32
            or d['retention']!='OWNER_APPROVED_RETAIN_TECHNICAL_AUDIT_NO_AUTODELETE'):
            raise history.Refused('SCOPE_LIMITS')
        path=Path(d['snapshot_path'])
        if (not path.is_absolute() or '..' in path.parts or path.name!='snapshot.sqlite'
            or path.is_relative_to('/home/rohit/maez/memory') or path.is_relative_to('/home/rohit/maez-ram-learning-window-001')):
            raise history.Refused('SNAPSHOT_ONLY')
        for key in ('snapshot_sha256','projection_sha256'):
            if len(d[key])!=64 or any(c not in '0123456789abcdef' for c in d[key]):raise history.Refused('DIGEST')
        if (len(d['identity'])!=7 or d['identity'][2:5]!=[os.getuid(),os.getgid(),0o600]
            or not 0<d['identity'][5]<=65536):raise history.Refused('IDENTITY')
        self.scope=d;self.token=object();self.grant=None;self.state=Path(state_directory)
        # New, host-chosen technical audit directory, independent of source.
        if not self.state.is_absolute() or '..' in self.state.parts:raise history.Refused('STATE_PATH')
        fd=os.open('/',os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
        try:
            for part in self.state.parts[1:]:
                new=os.open(part,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=fd);os.close(fd);fd=new
            st=os.fstat(fd)
            if st.st_uid!=os.getuid() or st.st_gid!=os.getgid() or stat.S_IMODE(st.st_mode)!=0o700:raise history.Refused('STATE_IDENTITY')
            self.fd=fd;fd=None
            self.scope_sha256=hashlib.sha256(json.dumps(d,sort_keys=True,separators=(',',':')).encode()).hexdigest()
            self._record('SESSION',{})  # O_EXCL: restart/rebind never resets spent state.
        finally:
            if fd is not None:os.close(fd)
    def _exists(self,name):
        try:os.stat(name+'.json',dir_fd=self.fd,follow_symlinks=False);return True
        except FileNotFoundError:return False
    def _record(self,name,fields):
        if name not in {'SESSION','READ_RESERVED','DELIVERY_RESERVED','REVOKED'}:raise history.Refused('EVENT')
        raw=json.dumps({'schema':'recorded_ram_session.v1','event':name,'scope_sha256':self.scope_sha256,**fields},sort_keys=True).encode()
        fd=os.open(name+'.json',os.O_CREAT|os.O_EXCL|os.O_WRONLY|os.O_NOFOLLOW,0o600,dir_fd=self.fd)
        with os.fdopen(fd,'wb') as f:f.write(raw);f.flush();os.fsync(f.fileno())
        os.fsync(self.fd)
    def verify(self,grant,token):
        try:
            return (token is self.token and grant==self.grant and not self._exists('REVOKED')
                and time.time()<self.scope['expires_at'] and grant.expires==self.scope['expires_at'])
        except Exception:return False
    def can_read(self,grant):return self.verify(grant,self.token) and not self._exists('READ_RESERVED')
    def reserve_read(self,grant,binding):
        if not self.can_read(grant):return False
        try:self._record('READ_RESERVED',{'generation':grant.generation,'pass_id':binding.pass_id,'wire_sha256':binding.wire_sha256});return True
        except FileExistsError:return False
    def reserve_delivery(self,result):
        if not self.verify(result.grant,self.token) or not self._exists('READ_RESERVED'):return False
        try:self._record('DELIVERY_RESERVED',{'generation':result.grant.generation,'pass_id':result.pass_id,'projection_sha256':result.projection_sha256});return True
        except FileExistsError:return False
    def bind(self):
        d=self.scope
        policy=history.HostPolicy(str(Path(d['snapshot_path']).parent),((d['snapshot_path'],d['source_id'],d['snapshot_sha256'],tuple(d['identity'])),),'EXPLICIT_OWNER_OPERATED_SESSION',900)
        history.bind_host(policy,self.verify,reserve_read=self.reserve_read,reserve_delivery=self.reserve_delivery,can_read=self.can_read)
        self.grant=history.Grant(d['snapshot_path'],d['source_id'],d['snapshot_sha256'],tuple(d['identity']),*d['window'],d['expires_at'],history._GENERATION+1,True,d['owner_reference'],expected_rows=d['rows'],projection_sha256=d['projection_sha256'])
        history.configure(self.grant,authorization=self.token)
        history.ENABLED=True
    def revoke(self):
        if not self._exists('REVOKED'):self._record('REVOKED',{'generation':self.grant.generation if self.grant else None})
    def close(self):
        if self.fd is not None:os.close(self.fd);self.fd=None
