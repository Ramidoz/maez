"""Trial-local Linux read view. No ingest, commands, writes or import-time IO.

No sensitivity-name/extension/UID/execute-bit/hardlink exclusion. Existing OS
permissions apply. Symlinks are disclosed for explicit target selection, never
silently followed. Raw paths/entries/windows are RAM results, not audit payloads.
"""
import base64
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import resource
import secrets
import selectors
import stat
import subprocess
import sys
import threading
import time


class ReadRefused(RuntimeError):
    pass


def validate_path(value):
    if type(value) is not str:raise ReadRefused('ABSOLUTE_PATH_REQUIRED')
    try:encoded=os.fsencode(value)
    except UnicodeError:raise ReadRefused('PATH_ENCODING') from None
    if (not value.startswith('/') or '\0' in value
            or '..' in value.split('/') or len(encoded)>4096):
        raise ReadRefused('ABSOLUTE_PATH_REQUIRED')
    return os.path.normpath(value)


def _stamp(info):
    return info.st_dev,info.st_ino,info.st_size,info.st_mtime_ns,info.st_ctime_ns


def _sha(raw):return hashlib.sha256(raw).hexdigest()


class MountPolicy:
    LOCAL=frozenset({'ext2','ext3','ext4','xfs','btrfs','tmpfs','ramfs'})
    def __init__(self,text):
        if type(text) is not str or len(text.encode())>1048576:raise ReadRefused('MOUNT_TABLE_UNKNOWN')
        self.mounts=[]
        for line in text.splitlines():
            fields=line.split()
            if '-' not in fields:raise ReadRefused('MOUNT_TABLE_UNKNOWN')
            dash=fields.index('-')
            if len(fields)<dash+4 or dash<6:raise ReadRefused('MOUNT_TABLE_UNKNOWN')
            point=re.sub(r'\\(040|011|012|134)',lambda m:chr(int(m[1],8)),fields[4])
            self.mounts.append((validate_path(point),fields[dash+1]))
        if not self.mounts or not any(p=='/' for p,_ in self.mounts):raise ReadRefused('MOUNT_TABLE_UNKNOWN')
        self.digest=_sha(text.encode())
    def classify(self,path):
        path=validate_path(path)
        matches=[(p,fs) for p,fs in self.mounts if path==p or path.startswith(p.rstrip('/')+'/')]
        if not matches:return {'supported':False,'filesystem':'UNKNOWN'}
        # Reject unsupported ancestors too: do not traverse an autofs/network
        # path merely because a deeper local mount is already visible.
        bad=[pair for pair in matches if pair[1] not in self.LOCAL]
        selected=max(bad or matches,key=lambda pair:len(pair[0]))
        return {'supported':not bad,'filesystem':selected[1]}


def _mount_policy():
    try:
        with open('/proc/self/mountinfo','rb') as f:data=f.read(1048577)
        return MountPolicy(data.decode('utf-8'))
    except Exception:raise ReadRefused('MOUNT_TABLE_UNKNOWN') from None


class _DirectReadView:
    def __init__(self, *, check, anchor='/', total_cap=262144, per_source_cap=65536,key=None):
        # anchor is trusted fixture injection only; production always uses '/'.
        self.anchor=validate_path(str(anchor));self.check=check
        self.root=os.open(self.anchor,os.O_PATH|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC)
        self.key=key or secrets.token_bytes(32)
        self.total_cap,self.per_source_cap=total_cap,per_source_cap
        self.used=0;self.source_used={};self.cursors={};self.closed=False

    def ref(self, value):
        return hmac.new(self.key,os.fsencode(value),hashlib.sha256).hexdigest()

    def _ready(self):
        self.check()
        if self.closed:raise ReadRefused('READ_VIEW_CLOSED')

    def _parts(self,path):
        path=validate_path(path)
        if self.anchor!='/':
            try:parts=Path(path).relative_to(self.anchor).parts
            except ValueError:raise ReadRefused('OUTSIDE_DISPOSABLE_FIXTURE') from None
        else:parts=Path(path).parts[1:]
        return path,parts

    def _parent(self,path):
        path,parts=self._parts(path);fd=os.dup(self.root)
        prefix=self.anchor.rstrip('/')
        try:
            for name in parts[:-1]:
                prefix+='/'+name
                info=os.stat(name,dir_fd=fd,follow_symlinks=False)
                if stat.S_ISLNK(info.st_mode):
                    target=os.readlink(name,dir_fd=fd)
                    return fd,None,{'name':path,'exists':None,'link_exists':True,'kind':'SYMLINK',
                        'link_path':prefix,'target':target,'not_followed':True}
                child=os.open(name,os.O_PATH|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC,dir_fd=fd)
                os.close(fd);fd=child
            return fd,parts[-1] if parts else '.',None
        except BaseException:
            os.close(fd);raise

    def _debit(self,amount,ref=None):
        if self.used+amount>self.total_cap:raise ReadRefused('OBSERVATION_BYTE_CAP')
        if ref is not None and self.source_used.get(ref,0)+amount>self.per_source_cap:
            raise ReadRefused('PER_SOURCE_READ_CAP')
        self.used+=amount
        if ref is not None:self.source_used[ref]=self.source_used.get(ref,0)+amount

    def read(self,path,offset,limit):
        self._ready()
        path=validate_path(path)
        topology=_mount_policy()
        classification=topology.classify(path)
        if not classification['supported']:
            return {'name':path,'exists':None,'kind':'UNSUPPORTED','status':'UNSUPPORTED_FILESYSTEM',
                'filesystem':classification['filesystem'],'window':None,'file_audit_sha256':None}
        if type(offset) is not int or not 0<=offset<2**63 or type(limit) is not int or not 1<=limit<=256:
            raise ReadRefused('READ_WINDOW')
        parent=None;handle=None
        try:
            parent,name,link=self._parent(path)
            if link is not None:
                self._debit(len(json.dumps(link,ensure_ascii=True).encode()))
                return dict(link,resource_ref=self.ref(path),window=None,file_audit_sha256=None)
            info=os.stat(name,dir_fd=parent,follow_symlinks=False)
            if stat.S_ISLNK(info.st_mode):
                result={'name':path,'exists':True,'kind':'SYMLINK','target':os.readlink(name,dir_fd=parent),
                    'not_followed':True,'window':None,'file_audit_sha256':None,'resource_ref':self.ref(path)}
                self._debit(len(json.dumps(result,ensure_ascii=True).encode()));return result
            if not stat.S_ISREG(info.st_mode):raise ReadRefused('UNSUPPORTED_NONREGULAR_STREAM')
            handle=os.open(name,os.O_RDONLY|os.O_NONBLOCK|os.O_NOFOLLOW|os.O_CLOEXEC,dir_fd=parent)
            before=os.fstat(handle)
            if not stat.S_ISREG(before.st_mode) or (info.st_dev,info.st_ino)!=(before.st_dev,before.st_ino):
                raise ReadRefused('SOURCE_REPLACED')
            resource=self.ref(f'file:{before.st_dev}:{before.st_ino}')
            available=min(self.total_cap-self.used,self.per_source_cap-self.source_used.get(resource,0))
            if available<limit:raise ReadRefused('READ_BYTE_RESERVATION_CAP')
            data=os.pread(handle,limit,offset)
            self._debit(len(data),resource)
            eof=False
            if (offset==0 and len(data)==before.st_size and before.st_size<=limit
                    and self.total_cap-self.used>=1
                    and self.per_source_cap-self.source_used.get(resource,0)>=1):
                probe=os.pread(handle,1,len(data))
                self._debit(len(probe),resource)
                eof=probe==b''  # an observed zero-byte RETURN, not a size inference
            after=os.fstat(handle)
            self._ready()
            if _stamp(before)!=_stamp(after):raise ReadRefused('SOURCE_CHANGED_DURING_READ')
            if _mount_policy().digest!=topology.digest:raise ReadRefused('MOUNT_TABLE_CHANGED')
            complete=offset==0 and len(data)==before.st_size and eof
            try:text=data.decode('utf-8');encoding='UTF8'
            except UnicodeError:text=None;encoding='BYTES_BASE64'
            return {'name':path,'exists':True,'kind':'REGULAR','resource_ref':resource,
                'offset':offset,'limit':limit,'returned_bytes':len(data),'file_bytes':before.st_size,
                'status':'OBSERVED','text':text,'encoding':encoding,'eof_observed':eof,
                'window':base64.b64encode(data).decode('ascii'),'window_sha256':_sha(data),
                'file_audit_sha256':_sha(data) if complete else None,
                'file_audit_is_full_exposure':complete,'declared_complete_window':complete,
                'stability':'FD_METADATA_STABLE_NOT_SNAPSHOT','version_digest':_sha(str(_stamp(before)).encode())}
        except FileNotFoundError:
            return {'name':path,'exists':False,'kind':'UNAVAILABLE','resource_ref':self.ref(path),
                'status':'NOT_FOUND','window':None,'file_audit_sha256':None}
        except OSError:
            return {'name':path,'exists':None,'kind':'UNAVAILABLE','status':'OS_READ_UNAVAILABLE',
                'window':None,'file_audit_sha256':None}
        finally:
            if handle is not None:os.close(handle)
            if parent is not None:os.close(parent)

    def discover(self,path,cursor=None,limit=16):
        self._ready();path=validate_path(path)
        topology=_mount_policy();classification=topology.classify(path)
        if not classification['supported']:
            return {'path':path,'entries':[],'cursor':None,'returned':0,'enumeration_complete':False,
                'status':'UNSUPPORTED_FILESYSTEM','filesystem':classification['filesystem']}
        if type(limit) is not int or not 1<=limit<=16:raise ReadRefused('DIRECTORY_PAGE_LIMIT')
        if cursor is None:
            if len(self.cursors)>=4:raise ReadRefused('OPEN_CURSOR_CAP')
            parent=None
            try:
                parent,name,link=self._parent(path)
                if link is not None:raise ReadRefused('SYMLINK_COMPONENT_SELECT_TARGET_EXPLICITLY')
                info=os.stat(name,dir_fd=parent,follow_symlinks=False)
                if stat.S_ISLNK(info.st_mode):raise ReadRefused('SYMLINK_SELECT_TARGET_EXPLICITLY')
                fd=os.open(name,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC,dir_fd=parent)
            except OSError:raise ReadRefused('OS_DIRECTORY_UNAVAILABLE') from None
            finally:
                if parent is not None:os.close(parent)
            token=secrets.token_hex(16)
            try:self.cursors[token]={'path':path,'fd':fd,'stamp':_stamp(os.fstat(fd)),
                'iterator':os.scandir(fd),'pending':None}
            except BaseException:os.close(fd);raise
        else:
            if type(cursor) is not str or cursor not in self.cursors:raise ReadRefused('UNKNOWN_CURSOR')
            token=cursor
        state=self.cursors[token]
        if state['path']!=path:raise ReadRefused('CURSOR_PATH_MISMATCH')
        entries=[];size=0;done=False
        try:
            if _stamp(os.fstat(state['fd']))!=state['stamp']:raise ReadRefused('DIRECTORY_CHANGED')
            while len(entries)<limit:
                self._ready()
                try:item=state.pop('pending',None) or next(state['iterator'])
                except StopIteration:done=True;break
                try:
                    child=topology.classify(path.rstrip('/')+'/'+item.name)
                    if not child['supported']:
                        row={'name':item.name,'kind':'UNSUPPORTED_MOUNT','filesystem':child['filesystem']}
                    else:
                        info=item.stat(follow_symlinks=False)
                        kind=('DIRECTORY' if stat.S_ISDIR(info.st_mode) else 'REGULAR' if stat.S_ISREG(info.st_mode)
                              else 'SYMLINK' if stat.S_ISLNK(info.st_mode) else 'SPECIAL')
                        row={'name':item.name,'kind':kind,'bytes':info.st_size}
                except OSError:row={'name':item.name,'kind':'UNAVAILABLE'}
                amount=len(json.dumps(row,ensure_ascii=True).encode())
                if size+amount>8192:state['pending']=item;break
                self._debit(amount);entries.append(row);size+=amount
            if _stamp(os.fstat(state['fd']))!=state['stamp']:raise ReadRefused('DIRECTORY_CHANGED')
            if _mount_policy().digest!=topology.digest:raise ReadRefused('MOUNT_TABLE_CHANGED')
            result={'path':path,'entries':entries,'cursor':None if done else token,
                'returned':len(entries),'enumeration_complete':done,'order':'FILESYSTEM_NOT_GLOBAL_SORT',
                'status':'LISTED','resource_ref':self.ref(path),'not_content_observations':True}
            if done:self._close_cursor(token)
            return result
        except BaseException:
            self._close_cursor(token);raise

    def _close_cursor(self,token):
        state=self.cursors.pop(token,None)
        if state is not None:state['iterator'].close();os.close(state['fd'])

    def close(self):
        if not self.closed:
            self.closed=True
            for token in tuple(self.cursors):self._close_cursor(token)
            os.close(self.root)


class LocalReadView:
    """Owned worker; private pipe only, no target IO under a caller's lock.

    A timeout/cancel permanently closes this reader; never restart/reconnect.
    Kill/reap is bounded, not a promise that uninterruptible kernel IO ended.
    """
    def __init__(self, *, check, anchor='/',total_cap=262144,per_source_cap=65536,
                 deadline=None,op_timeout=2.0,fixture_worker=None):
        self.check=check;self.anchor=validate_path(str(anchor))
        self.total_cap,self.per_source_cap=total_cap,per_source_cap
        expires=time.monotonic()+900
        self.deadline=deadline or (lambda:expires)
        self.op_timeout=op_timeout;self.fixture_worker=fixture_worker
        self.key=secrets.token_bytes(32);self.used=0;self.process=None
        self.cancelled=threading.Event();self.io_lock=threading.Lock()
        self.last_diagnostics={'status':'NOT_STARTED','physical_exit':'UNKNOWN'}
        self.initialized=False;self.ordinal=0
    def ref(self,value):return hmac.new(self.key,os.fsencode(value),hashlib.sha256).hexdigest()
    def _start(self):
        if self.process is not None:return
        self.check()
        if self.cancelled.is_set():raise ReadRefused('READ_VIEW_CLOSED')
        source=str(self.fixture_worker or Path(__file__).resolve())
        self.process=subprocess.Popen([sys.executable,'-I','-S','-B',source,'--worker'],
            stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,close_fds=True,
            env={'PATH':'/usr/bin:/bin','LANG':'C.UTF-8'})
        if self.cancelled.is_set():self.cancel();raise ReadRefused('READ_VIEW_CLOSED')
    def _exchange(self,request):
        self._start();process=self.process
        self.ordinal+=1;request=dict(request,ordinal=self.ordinal)
        data=(json.dumps(request,ensure_ascii=True,allow_nan=False)+'\n').encode()
        if len(data)>16384:raise ReadRefused('IO_REQUEST_CAP')
        end=min(self.deadline(),time.monotonic()+self.op_timeout)
        received=bytearray();offset=0
        with selectors.DefaultSelector() as selector:
            os.set_blocking(process.stdin.fileno(),False);os.set_blocking(process.stdout.fileno(),False)
            selector.register(process.stdin,selectors.EVENT_WRITE)
            selector.register(process.stdout,selectors.EVENT_READ)
            while time.monotonic()<end:
                if self.cancelled.is_set():raise ReadRefused('IO_CANCELLED')
                for key,_ in selector.select(min(.05,max(0,end-time.monotonic()))):
                    if key.fileobj is process.stdin:
                        try:offset+=os.write(key.fd,data[offset:])
                        except BlockingIOError:continue
                        if offset==len(data):selector.unregister(process.stdin)
                    else:
                        try:chunk=os.read(key.fd,65537-len(received))
                        except BlockingIOError:continue
                        if not chunk:raise ReadRefused('IO_WORKER_DISCONNECTED')
                        received.extend(chunk)
                        if len(received)>65536:raise ReadRefused('IO_RESULT_CAP')
                        if b'\n' in received:
                            if not received.endswith(b'\n') or received.count(b'\n')!=1:raise ReadRefused('IO_FRAME')
                            reply=json.loads(received)
                            if type(reply) is not dict or reply.get('ordinal')!=self.ordinal:raise ReadRefused('IO_FRAME')
                            self.check()
                            if self.cancelled.is_set() or time.monotonic()>=end:raise ReadRefused('IO_LATE_RESULT')
                            return reply
            raise ReadRefused('IO_TIMEOUT')
    def _request(self,operation,**params):
        if not self.io_lock.acquire(blocking=False):raise ReadRefused('IO_BUSY')
        try:
            self.check()
            if self.cancelled.is_set():raise ReadRefused('READ_VIEW_CLOSED')
            if not self.initialized:
                response=self._exchange({'operation':'init','anchor':self.anchor,'key':self.key.hex(),
                    'total_cap':self.total_cap,'per_source_cap':self.per_source_cap})
                if response.get('status')!='READY':raise ReadRefused('IO_INIT')
                self.initialized=True
            reply=self._exchange({'operation':operation,**params})
            self.used=reply['used']
            self.last_diagnostics={'status':reply['status'],'worker_pid':self.process.pid,'physical_exit':'NOT_REQUESTED'}
            if reply['status']=='REFUSED':
                raise ReadRefused(reply['reason'])
            return reply['result']
        except BaseException:
            self.cancel();self._reap()
            raise
        finally:self.io_lock.release()
    def read(self,path,offset,limit):return self._request('read',path=path,offset=offset,limit=limit)
    def discover(self,path,cursor=None,limit=16):return self._request('list',path=path,cursor=cursor,limit=limit)
    def cancel(self):
        self.cancelled.set();process=self.process
        if process is not None and process.poll() is None:
            try:process.kill()
            except ProcessLookupError:pass
    def _reap(self):
        process=self.process
        if process is None:return
        try:process.wait(timeout=.2);ended=True
        except subprocess.TimeoutExpired:ended=False
        for pipe in (process.stdin,process.stdout):
            if pipe is not None:pipe.close()
        self.last_diagnostics={'status':'CLOSED','worker_pid':process.pid,
            'physical_exit':'CONFIRMED' if ended else 'UNKNOWN_PENDING_KERNEL_IO','returncode':process.returncode}
    def close(self):
        self.cancel()
        if self.io_lock.acquire(blocking=False):
            try:self._reap()
            finally:self.io_lock.release()


def _worker():
    # Executed ONLY in fixed owned organ child, never shell/model source code.
    for kind,cap in ((resource.RLIMIT_CPU,2),(resource.RLIMIT_AS,128*1048576),
            (resource.RLIMIT_NOFILE,32),(resource.RLIMIT_FSIZE,0),(resource.RLIMIT_CORE,0)):
        hard=resource.getrlimit(kind)[1]
        if hard!=resource.RLIM_INFINITY:cap=min(cap,hard)
        resource.setrlimit(kind,(cap,cap))
    view=None;last=0;expires=time.monotonic()+900
    ordinary={'OS_DIRECTORY_UNAVAILABLE','UNSUPPORTED_NONREGULAR_STREAM','SYMLINK_COMPONENT_SELECT_TARGET_EXPLICITLY',
        'SYMLINK_SELECT_TARGET_EXPLICITLY','DIRECTORY_CHANGED','SOURCE_CHANGED_DURING_READ',
        'MOUNT_TABLE_CHANGED','MOUNT_TABLE_UNKNOWN','SOURCE_REPLACED'}
    try:
        while time.monotonic()<expires:
            readable,_,_=__import__('select').select([sys.stdin],[],[],max(0,expires-time.monotonic()))
            if not readable:break
            line=sys.stdin.buffer.readline(16385)
            if not line:break
            request=json.loads(line)
            if len(line)>16384 or type(request) is not dict or request.get('ordinal')!=last+1:break
            last+=1;operation=request.get('operation')
            if operation=='init' and view is None:
                view=_DirectReadView(check=lambda:None,anchor=request['anchor'],key=bytes.fromhex(request['key']),
                    total_cap=request['total_cap'],per_source_cap=request['per_source_cap'])
                reply={'ordinal':last,'status':'READY'}
            else:
                if view is None:break
                try:
                    if operation=='read':result=view.read(request['path'],request['offset'],request['limit'])
                    elif operation=='list':result=view.discover(request['path'],request['cursor'],request['limit'])
                    else:raise ReadRefused('IO_OPERATION')
                    reply={'ordinal':last,'status':'RESULT','result':result,'used':view.used}
                except ReadRefused as exc:
                    if str(exc) in ordinary:
                        result={'name':request.get('path'),'path':request.get('path'),'exists':None,
                            'kind':'UNAVAILABLE','status':str(exc),'window':None,'file_audit_sha256':None,
                            'entries':[],'cursor':None,'returned':0,'enumeration_complete':False}
                        reply={'ordinal':last,'status':'RESULT','result':result,'used':view.used}
                    else:reply={'ordinal':last,'status':'REFUSED','reason':str(exc),'used':view.used}
            sys.stdout.write(json.dumps(reply,ensure_ascii=True,allow_nan=False)+'\n');sys.stdout.flush()
    except BaseException:
        pass  # no arbitrary exception/path/content to stderr or operator logs
    finally:
        if view is not None:view.close()


if __name__=='__main__' and sys.argv[1:]==['--worker']:
    _worker()
