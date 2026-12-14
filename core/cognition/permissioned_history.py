"""Default-OFF permissioned technical snapshot lookup; no production grant ships.

Only trusted host code may install/revoke Grant. Model text cannot select paths,
windows, columns, budgets or permission. First source is an explicitly approved
immutable *snapshot*, never the active lived database. Same-UID host authority is
not cryptographic authentication. No model call or source opening on import.
"""
from __future__ import annotations
import contextlib, contextvars, dataclasses, hashlib, json, math, os, sqlite3
import stat, threading, time, uuid, re
from pathlib import Path
from urllib.parse import quote

ENABLED = False
CAPABILITY = 'technical_history'
OPERATION = 'recorded_ram_window_v1'
_LOCK = threading.RLock()
_POLICY = None
_VERIFIER = None
_READ_PERMIT = None
_DELIVERY_PERMIT = None
_AUTHORIZATION = None
_CAN_READ = None
_GRANT = None
_GENERATION = 0
_PASSES = {}
_ACTIVE = contextvars.ContextVar('permissioned_history_pass',default=None)

class Refused(ValueError):
    pass

@dataclasses.dataclass(frozen=True, repr=False)
class Grant:
    path: str
    source_id: str
    version: str
    identity: tuple  # dev,ino,uid,gid,mode,size,mtime_ns; owner-pinned snapshot
    start: float
    end: float
    expires: float
    generation: int
    immutable_snapshot: bool
    owner_reference: str
    max_rows: int = 32
    max_bytes: int = 16384
    expected_rows: int = 0
    projection_sha256: str = ""


@dataclasses.dataclass(frozen=True, repr=False)
class HostPolicy:
    # Required host-selected inputs. No default directory, source or issuer.
    snapshot_directory: str
    allowed_sources: tuple  # exact (path,source_id,version,identity) tuples
    issuer_reference: str
    max_ttl_seconds: int


def bind_host(policy, verifier, *, reserve_read=None, reserve_delivery=None, can_read=None):
    """Unbound host integration hook, not authentication or a model capability.

    Production must supply a separately reviewed owner issuer/verifier. A callable
    or same-UID object alone does not prove owner consent. Rebinding revokes.
    """
    global _POLICY,_VERIFIER,_GRANT,_GENERATION,_READ_PERMIT,_DELIVERY_PERMIT,_CAN_READ
    if (not isinstance(policy,HostPolicy) or not callable(verifier) or not callable(reserve_read) or not callable(reserve_delivery)
        or not policy.issuer_reference or not 0<policy.max_ttl_seconds<=900
        or not policy.allowed_sources or not Path(policy.snapshot_directory).is_absolute()):
        raise Refused('HOST_POLICY_UNBOUND')
    with _LOCK:
        _GRANT=None;_GENERATION+=1;_POLICY=policy;_VERIFIER=verifier
        _READ_PERMIT=reserve_read;_DELIVERY_PERMIT=reserve_delivery;_CAN_READ=can_read


def _emit(status, result=None, binding=None, grant=None, wire='', ancestry=''):
    """Fixed content-free schema to the existing capability witness sink.

    The existing sink is best-effort/non-fsynced; no durable witness guarantee.
    No raw model/source text, source path, owner reference or operational identity.
    """
    if status not in {'READ_COMPLETE','READ_REFUSED','NOMINATION_REFUSED','OMITTED',
                      'PACKET_READY','DISPATCH_INTENT','SOCKET_RETURNED','OUTPUT_BOUND'}:
        return
    try:
        from core.cognition import capability_router
        if result is not None:grant=result.grant
        record=dict(schema='technical_history_trace.v1',capability=CAPABILITY,status=status,
            utc_seconds=int(time.time()),pass_id=result.pass_id if result else getattr(binding,'pass_id',''),
            nomination_wire_sha256=result.wire_sha256 if result else getattr(binding,'wire_sha256',''),
            source_projection_sha256=result.projection_sha256 if result else '',
            source_version_sha256=hashlib.sha256((grant.source_id+'\0'+grant.version).encode()).hexdigest() if grant else '',
            grant_generation=grant.generation if grant else None,delivery_wire_sha256=wire,
            ancestry_pass_id=ancestry if isinstance(ancestry,str) and ancestry.startswith('ip_') and len(ancestry)==19 else '')
        capability_router.record_receipt(record)
    except Exception:pass  # audit failure cannot suppress ordinary thinking


def valid_source_id(value):
    # Host-controlled identity is a token, never free-form model instructions.
    return isinstance(value,str) and re.fullmatch(r'[a-z0-9_.-]{1,64}',value,re.ASCII) is not None


def configure(grant, *, authorization=None):
    """Host-only integration seam, NOT a model tool or authenticated UI.

    An installer does not call this. Future owner-selected host binding must be
    separately reviewed. Generations monotone only within this process.
    """
    global _GRANT,_GENERATION,_AUTHORIZATION
    with _LOCK:
        if grant is not None:
            if (_POLICY is None or _VERIFIER is None or not isinstance(grant,Grant)
                or (grant.path,grant.source_id,grant.version,grant.identity) not in _POLICY.allowed_sources
                or Path(grant.path).parent != Path(_POLICY.snapshot_directory)
                or not 0<grant.expires-time.time()<=_POLICY.max_ttl_seconds):
                raise Refused('HOST_SOURCE_ALLOWANCE_REQUIRED')
            try:verified=_VERIFIER(grant,authorization) is True
            except Exception:verified=False
            if not verified:raise Refused('ISSUER_REFUSED')
            if (not isinstance(grant,Grant) or type(grant.generation) is not int
                    or grant.generation<=_GENERATION or not grant.owner_reference
                    or not grant.immutable_snapshot or not 0<grant.max_rows<=32
                    or not 0<grant.max_bytes<=16384 or not 0<grant.end-grant.start<=900
                    or not all(math.isfinite(x) for x in (grant.start,grant.end,grant.expires))
                    or not valid_source_id(grant.source_id) or len(grant.version)!=64 or any(c not in "0123456789abcdef" for c in grant.version)
                    or not 1<=grant.expected_rows<=grant.max_rows or len(grant.projection_sha256)!=64):raise Refused('GRANT_INVALID')
            # Live/private source is NOT supported by this first aperture.
            path=Path(grant.path)
            if (not path.is_absolute() or '..' in path.parts or
                path.is_relative_to('/home/rohit/maez/memory') or
                path.is_relative_to('/home/rohit/maez-ram-learning-window-001')):
                raise Refused('SNAPSHOT_SOURCE_ONLY')
            _GENERATION=grant.generation
        else:_GENERATION+=1
        _GRANT=grant;_AUTHORIZATION=authorization


def current():
    with _LOCK:
        return _GRANT if ENABLED and _GRANT is not None and time.time()<_GRANT.expires else None


def available():
    try:_valid(current());return True
    except Exception:return False


def transport_supported():
    try:
        from core.routing import llm_client
        return (llm_client.active_backend()==llm_client.BACKEND_LLAMACPP and
                llm_client._llamacpp_base_url().rstrip('/') in
                ('http://127.0.0.1:8080','http://127.0.0.1:8080/v1'))
    except Exception:return False


def advertisable():
    try:return available() and transport_supported() and callable(_CAN_READ) and _CAN_READ(current()) is True
    except Exception:return False


def _valid(grant):
    if grant is None or current()!=grant:raise Refused('AUTHORITY_EXPIRED_OR_REVOKED')
    try:verified=_VERIFIER(grant,_AUTHORIZATION) is True
    except Exception:verified=False
    if not verified:raise Refused('ISSUER_REVOKED')


def _identity(s):return (s.st_dev,s.st_ino,s.st_uid,s.st_gid,stat.S_IMODE(s.st_mode),s.st_size,s.st_mtime_ns)


@dataclasses.dataclass(frozen=True)
class HostPass:
    pass_id: str
    wire_sha256: str
    output_sha256: str
    context: tuple


class Turn:
    """Observer for ordinary calls; a lease alone constrains history delivery."""
    def __init__(self,messages,lease=None,ordinary_messages=None,context=None,context_check=None):
        self.messages=json.loads(json.dumps(messages))
        self.context=context;self.context_check=context_check
        self.lease=lease;self.wire='';self.used=False;self.delivering=False
        self.ordinary=json.loads(json.dumps(ordinary_messages)) if lease else self.messages
        if lease and not isinstance(self.ordinary,list):raise Refused('EXPLICIT_ORDINARY_REQUIRED')
        self.final_messages=None;self.final_ordinary=None
    def ordinary_only(self):
        if self.lease:_emit('OMITTED',self.lease.result)
        self.delivering=False
        return self.ordinary
    def prepare_messages(self,messages,sanitizer):
        # Actual transport calls this AFTER its native sanitizer. Compare like
        # stages. Source bundle itself must remain exact; otherwise omit it.
        self.final_ordinary=sanitizer(self.ordinary)
        self.final_messages=messages
        if self.lease:
            try:
                if messages!=sanitizer(self.messages):raise Refused('MESSAGE_DRIFT')
                if json.dumps(messages).count(json.dumps(self.lease.result.text)[1:-1])!=1:
                    raise Refused('BUNDLE_CHANGED')
                _valid(self.lease.result.grant)
            except Exception:
                self.final_messages=self.final_ordinary;self.ordinary_only()
        return self.final_messages
    def before_wire(self,body,url):
        if self.lease and self.used:raise Refused('NO_HISTORY_RETRY')
        self.used=True
        supported=url.rstrip('/') in ('http://127.0.0.1:8080','http://127.0.0.1:8080/v1')
        if self.lease:
            # No authoritative ordinary fallback -> refuse this consumed lease,
            # never retry. A later cycle has no pending item and proceeds normally.
            if self.final_ordinary is None:
                from core.routing.llm_client import _sanitize_messages_for_llamacpp
                self.final_ordinary=_sanitize_messages_for_llamacpp(self.ordinary)
                self.final_messages=self.final_ordinary
                self.ordinary_only()
            payload=json.loads(body)
            try:
                if not supported or payload.get('messages')!=self.final_messages:
                    raise Refused('FINAL_MESSAGE_DRIFT')
                if self.final_messages==self.final_ordinary:raise Refused('ALREADY_OMITTED')
                expected=(self.lease.result.context[0]+1,self.lease.result.context[1])
                if not callable(self.context_check) or self.context_check()!=expected:
                    raise Refused('CONTEXT_CHANGED')
                self.lease.check();self.delivering=True
            except Exception:
                payload['messages']=self.final_ordinary
                body=json.dumps(payload).encode('utf-8');self.ordinary_only()
            if self.delivering:_emit('DISPATCH_INTENT',self.lease.result,wire=hashlib.sha256(body).hexdigest())
        self.wire=hashlib.sha256(body).hexdigest() if supported else ''
        return body
    def after_wire(self):
        if self.delivering:_emit('SOCKET_RETURNED',self.lease.result,wire=self.wire)
    def finish(self,text,ancestry=''):
        if not self.wire or not self.used or not isinstance(self.context,tuple) or len(self.context)!=2:return None
        value=HostPass(ancestry if isinstance(ancestry,str) and ancestry.startswith('ip_') and len(ancestry)==19 else 'ip_'+uuid.uuid4().hex[:16],self.wire,hashlib.sha256(text.encode()).hexdigest(),self.context)
        with _LOCK:
            now=time.monotonic()
            for key,(_,issued) in tuple(_PASSES.items()):
                if now-issued>60:_PASSES.pop(key,None)
            if len(_PASSES)>=64:return None
            _PASSES[id(value)]=(value,now)
        _emit('OUTPUT_BOUND',binding=value,grant=current(),ancestry=ancestry)
        return value


@contextlib.contextmanager
def nomination_scope(binding,raw_output,final_output,*,context=None):
    # final_output is supplied by actual daemon _extract_final, not arbitrary
    # source authority; raw output must match host response receipt exactly.
    with _LOCK:
        saved=_PASSES.pop(id(binding),None)
        if (not isinstance(binding,HostPass) or saved is None or saved[0] is not binding
                or context!=binding.context or time.monotonic()-saved[1]>60
                or hashlib.sha256(raw_output.encode()).hexdigest()!=binding.output_sha256):
            _emit('NOMINATION_REFUSED',binding=saved[0] if saved else None,grant=current())
            raise Refused('PRODUCER_UNVERIFIED')
    token=_ACTIVE.set((binding,hashlib.sha256(final_output.encode()).hexdigest()))
    try:yield binding.pass_id
    except Exception:
        _emit('NOMINATION_REFUSED',binding=binding,grant=current())
        raise
    finally:_ACTIVE.reset(token)


@dataclasses.dataclass(frozen=True, repr=False)
class Result:
    grant: Grant
    text: str = dataclasses.field(repr=False)
    projection_sha256: str = ''
    pass_id: str = ''
    wire_sha256: str = ''
    context: tuple = ()
    def __str__(self):return 'TECHNICAL_HISTORY_TYPED_RESULT_RECORDED_ONLY'


def read(operation):
    grant=current();active=_ACTIVE.get()
    if operation!=OPERATION or grant is None or active is None:raise Refused('NO_SOURCE_AUTHORITY')
    if not valid_source_id(grant.source_id):raise Refused('SOURCE_ID_TOKEN')
    _valid(grant)
    if _READ_PERMIT is None or _READ_PERMIT(grant,active[0]) is not True:
        raise Refused('SOURCE_READ_QUOTA_SPENT')
    path=Path(grant.path)
    # No symlink ancestors or file; inspect only owner-selected snapshot path.
    for parent in reversed(path.parents):
        if stat.S_ISLNK(parent.lstat().st_mode):raise Refused('SYMLINK')
    # O_NONBLOCK: a FIFO/device at the grant path must never block the cycle; type is validated by fstat before any read.
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK|os.O_CLOEXEC)
    try:
        before=os.fstat(fd)
        if (not stat.S_ISREG(before.st_mode) or before.st_nlink!=1 or
                _identity(before)!=grant.identity or before.st_uid!=os.getuid() or
                stat.S_IMODE(before.st_mode)!=0o600 or before.st_size>65536):
            raise Refused('SOURCE_IDENTITY')
        data=os.read(fd,65537)
        if len(data)!=before.st_size or hashlib.sha256(data).hexdigest()!=grant.version:raise Refused('SNAPSHOT_HASH')
        header=data[:100]
        if header[:16]!=b'SQLite format 3\x00' or header[18:20]!=b'\x01\x01':raise Refused('WAL_OR_SCHEMA_UNSUPPORTED')
        # immutable=1 is valid ONLY under this explicit immutable-snapshot grant.
        # It disables disk locking/journal writes; active live DB is rejected.
        for suffix in ('-wal','-shm','-journal'):
            try:os.lstat(str(path)+suffix)
            except FileNotFoundError:pass
            else:raise Refused('SIDECAR_UNSUPPORTED')
        _valid(grant)
        # Query the exact verified FD bytes, never reopen a mutable pathname.
        conn=sqlite3.connect(':memory:');conn.deserialize(data)
        try:
            conn.execute('PRAGMA query_only=ON');conn.execute('PRAGMA trusted_schema=OFF')
            if conn.execute("SELECT name FROM sqlite_schema WHERE type='table'").fetchall()!=[('samples',)]:raise Refused('SCHEMA_DRIFT')
            schema=conn.execute('PRAGMA table_info(samples)').fetchall()
            if [(r[1],r[2],r[3]) for r in schema]!=[('source_rowid','INTEGER',1),('ts','REAL',1),('ram_pct','REAL',1)]:
                raise Refused('SCHEMA_DRIFT')
            def authorize(action,a,b,*_):
                if action==sqlite3.SQLITE_SELECT:return sqlite3.SQLITE_OK
                if action==sqlite3.SQLITE_READ and a=='samples' and b in ('source_rowid','ts','ram_pct'):
                    return sqlite3.SQLITE_OK
                return sqlite3.SQLITE_DENY
            conn.set_authorizer(authorize)
            deadline=time.monotonic()+2
            conn.set_progress_handler(lambda:int(time.monotonic()>deadline),100)
            rows=conn.execute('SELECT source_rowid,ts,ram_pct FROM samples ORDER BY ts,source_rowid LIMIT ?',
                              (grant.max_rows+1,)).fetchall()
        finally:conn.close()
        if _identity(os.fstat(fd))!=grant.identity or _identity(path.lstat())!=grant.identity:raise Refused('SOURCE_CHANGED')
    finally:os.close(fd)
    _valid(grant)
    if not rows:raise Refused('EMPTY_WINDOW')
    if len(rows)>grant.max_rows:raise Refused('OVER_CAP')
    if len(rows)!=grant.expected_rows:raise Refused('INCOMPLETE_SNAPSHOT')
    seen=set()
    for ident,ts,value in rows:
        if (type(ident) is not int or ident in seen or type(ts) not in (int,float)
                or type(value) not in (int,float) or not math.isfinite(ts) or not math.isfinite(value)
                or not grant.start<=ts<grant.end or not 0<=value<=100):raise Refused('RECORD_UNKNOWN')
        seen.add(ident)
    projection=json.dumps(rows,separators=(',',':'),allow_nan=False)
    digest=hashlib.sha256(projection.encode()).hexdigest()
    if digest!=grant.projection_sha256:raise Refused('PROJECTION_HASH')
    text=json.dumps(dict(kind='recorded_ram_window',standing='recorded_only/UNKNOWN',source_id=grant.source_id,
        version=grant.version,projection_sha256=digest,window=[grant.start,grant.end],count=len(rows),complete=True,
        columns=['source_snapshot_local_rowid','cycle_start_unix_seconds','ram_pct'],rows=rows,
        caveats=['not exact sensor time','sensor success and boot UNKNOWN','zero AMBIGUOUS',
                 'validity and negation UNKNOWN','bounded selected window only; no trend/causal claim']),separators=(',',':'))
    if len(text.encode())>grant.max_bytes:raise Refused('BYTE_CAP')
    result=Result(grant,text,digest,active[0].pass_id,active[0].wire_sha256,active[0].context)
    _emit('READ_COMPLETE',result)
    return result


@dataclasses.dataclass
class Lease:
    result: Result
    used: bool = False
    def check(self):
        if self.used:raise Refused('DELIVERY_ALREADY_ATTEMPTED')
        self.used=True
        _valid(self.result.grant)
        if _identity(Path(self.result.grant.path).lstat())!=self.result.grant.identity:raise Refused('SOURCE_CHANGED')
        if _DELIVERY_PERMIT is None or _DELIVERY_PERMIT(self.result) is not True:raise Refused('DELIVERY_QUOTA_SPENT')


def take(engine,context=None):
    result=getattr(engine,'_history_pending',None);engine._history_pending=None
    if not isinstance(result,Result):return None
    try:
        _valid(result.grant)
        if len(result.context)!=2 or context!=(result.context[0]+1,result.context[1]):raise Refused('CONTEXT_CHANGED')
    except Refused:
        _emit('OMITTED',result);return None
    return result


def chat(call,*,messages,lease=None,ordinary_messages=None,history_context=None,history_context_check=None,**kwargs):
    """Exactly one existing call. Unavailable history never constrains ordinary."""
    if lease is None and (not advertisable() or kwargs.get('stream')):
        return call(messages=messages,**kwargs)
    try:turn=Turn(messages,lease,ordinary_messages,history_context,history_context_check)
    except Exception:
        if lease is not None:
            _emit('OMITTED',lease.result)
            # The daemon supplies this exact independent pre-history message
            # list; never reverse-parse a potentially changed history prompt.
            return call(messages=ordinary_messages,**kwargs)
        return call(messages=messages,**kwargs)
    if not (available() and transport_supported()) or kwargs.get('stream'):
        return call(messages=turn.ordinary_only(),**kwargs)
    response=call(messages=messages,history_ticket=turn,**kwargs)
    try:response.history_binding=turn.finish(response.message.content or '',getattr(response,'pass_id',''))
    except Exception:pass  # optional observer must not break an ordinary response
    return response

@dataclasses.dataclass(frozen=True)
class Routed:
    result: Result | None = dataclasses.field(repr=False)
    capability: str = CAPABILITY
    @property
    def executed(self):return isinstance(self.result,Result)
    def __str__(self):raise Refused('TYPED_CHANNEL_ONLY')
