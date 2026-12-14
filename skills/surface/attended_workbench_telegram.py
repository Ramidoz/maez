"""One attended Telegram trial; no import-time IO, token, network or model client.

Only bound by build_telegram_adapter in the daemon that owns the coordinator.
PTB supplies identity; message text/forward metadata never grants authority.
The metadata latch is replay custody, NOT human cryptographic authentication.
"""
import asyncio
from datetime import datetime, timezone
import json
import os
import re
import stat

OWNER_CHANNEL = 'EXISTING_NATIVE_TELEGRAM_NUMERIC_OWNER_PRIVATE_CHAT'
COMMANDS = {'/maez_trial_start', '/maez_trial_status', '/maez_trial_stop'}
LATCH = 'telegram-attended-once'
HEX32 = re.compile(r'[0-9a-f]{32}')
EVENT = re.compile(r'E_([0-9]+)_([0-9]+)\.json')


def _numeric(value):
    return type(value) is int and 0 < value < 2**63


def _valid_stop(value):
    return (type(value) is dict and set(value)=={'schema','update','message'}
        and value['schema']=='maez.telegram.attended.stopped.v1'
        and _numeric(value['update']) and _numeric(value['message']))


def _dir(path):
    """No symlink ancestor; only the final state directory must be private."""
    from pathlib import Path
    path = Path(path)
    if not path.is_absolute() or '..' in path.parts:
        raise ValueError('STATE_PATH')
    fd = os.open('/', os.O_RDONLY | os.O_DIRECTORY)
    try:
        for component in path.parts[1:]:
            child = os.open(component, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd); fd = child
        info = os.fstat(fd)
        if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
            raise ValueError('STATE_OWNER_MODE')
        return fd
    except BaseException:
        os.close(fd)
        raise


def _save(fd, name, value):
    raw = (json.dumps(value, sort_keys=True, separators=(',', ':'))+'\n').encode('ascii')
    if len(raw) > 1024:
        raise ValueError('METADATA_CAP')
    out = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=fd)
    try:
        with os.fdopen(out, 'wb', closefd=False) as stream:
            stream.write(raw); stream.flush(); os.fsync(stream.fileno())
    finally:
        os.close(out)
    os.fsync(fd)


def _read(fd, name):
    src = os.open(name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=fd)
    try:
        info = os.fstat(src)
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.getuid()
                or stat.S_IMODE(info.st_mode) != 0o600 or info.st_size > 1024):
            raise ValueError('METADATA_OWNER_TYPE_CAP')
        raw = os.read(src,1025)
        if len(raw) != info.st_size:
            raise ValueError('METADATA_READ')
        def unique(items):
            result={}
            for key,value in items:
                if key in result: raise ValueError('DUPLICATE_METADATA_KEY')
                result[key]=value
            return result
        return json.loads(raw, object_pairs_hook=unique)
    finally:
        os.close(src)


class TelegramAttendedTrial:
    def __init__(self, adapter, daemon, authorized_users, *, coordinator=None, run_native=None):
        # These injection seams are source-only QA dependencies, never accepted
        # from update text, callback data, environment or an authority JSON.
        if coordinator is None:
            from core.learning import attended_workbench_trial as coordinator
        self.native, self.daemon, self.adapter = coordinator, daemon, adapter
        configured = getattr(getattr(daemon,'telegram',None),'authorized_user',None)
        self.owner = configured if (_numeric(configured) and authorized_users == [configured]) else None
        self.parent = coordinator._scope_root() / 'state'
        self.run_native = run_native or self._run_native
        self.mode, self.session, self.ticket = 'OFF', None, None
        self.used, self.loaded = False, False
        self.unavailable = False  # storage cannot grant or hijack ordinary chat
        self.last_update = self.last_message = 0
        self.poll_task = None
        self.epoch = 0
        self.lock = asyncio.Lock()

    def _run_native(self, *, text, owner_id, chat_id):
        # Exact native attended call shape from the deployed daemon owner route.
        from core.brain.brain_loop import run_brain_loop
        if getattr(self.daemon,'actions',None) is None:
            raise self.native.Hold('NATIVE_BODY_UNAVAILABLE')
        return run_brain_loop(text, action_engine=self.daemon.actions,
            get_pipeline=None, user_id=owner_id, chat_id=chat_id,
            surface='attended_workbench', max_iters=16, return_structured=True)

    def _binding(self):
        binding = getattr(self.daemon,'_attended_workbench_trial',None)
        return binding if self.session and getattr(binding,'session_id',None)==self.session else None

    def _load(self):
        if self.loaded:
            return
        self.loaded=True
        try:
            parent = _dir(self.parent)
        except Exception:
            # No safely observed claim. Disable trial, never manufacture one
            # and divert ordinary chat/buttons merely because storage failed.
            self.unavailable=True
            return
        try:
            try:
                info = os.stat(LATCH, dir_fd=parent, follow_symlinks=False)
            except FileNotFoundError:
                return
            self.used=True
            if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode)!=0o700:
                raise ValueError('LATCH_TYPE_OWNER_MODE')
            fd=os.open(LATCH,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=parent)
            try:
                try:
                    stopped=_read(fd,'STOPPED.json')
                except FileNotFoundError:
                    pass
                else:
                    if not _valid_stop(stopped): raise ValueError('STOPPED_SHAPE')
                    # Fresh authenticated owner Stop covers earlier message
                    # IDs, even if the old claim was partial or its log full.
                    # Preserve retired evidence; no replay scan/repair/renewal.
                    self.last_update,self.last_message=stopped['update'],stopped['message']
                    self.mode='OFF'
                    return
                names=os.listdir(fd)
                if len(names)>257 or 'CLAIM.json' not in names:
                    raise ValueError('LATCH_PARTIAL_OR_CAP')
                claim=_read(fd,'CLAIM.json')
                if (type(claim) is not dict or set(claim)!={'schema','update','message','source'}
                        or claim['schema']!='maez.telegram.attended.once.v1'
                        or claim['source']!=OWNER_CHANNEL or not _numeric(claim['update'])
                        or not _numeric(claim['message'])):
                    raise ValueError('LATCH_CLAIM')
                self.last_update,self.last_message=claim['update'],claim['message']
                for name in names:
                    if name=='CLAIM.json': continue
                    match=EVENT.fullmatch(name)
                    if not match: raise ValueError('LATCH_ROSTER')
                    row=_read(fd,name)
                    u,m=map(int,match.groups())
                    if row!={'update':u,'message':m} or not _numeric(u) or not _numeric(m):
                        raise ValueError('LATCH_EVENT')
                    self.last_update=max(self.last_update,u)
                    self.last_message=max(self.last_message,m)
            finally:
                os.close(fd)
            self.mode='RECOVERY_HOLD'  # never infer an active session after restart
        except Exception:
            self.unavailable=True
            self.mode='RECOVERY_HOLD' if self.used else 'OFF'
        finally:
            os.close(parent)

    def _persist_stop(self, u, m):
        if not self.used:
            return True  # no claim to acknowledge; do not create trial state
        try:
            parent=_dir(self.parent)
            try:
                fd=os.open(LATCH,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=parent)
                try:
                    info=os.fstat(fd)
                    if info.st_uid!=os.getuid() or stat.S_IMODE(info.st_mode)!=0o700:
                        raise ValueError('LATCH_OWNER_MODE')
                    try:
                        _save(fd,'STOPPED.json',{'schema':'maez.telegram.attended.stopped.v1',
                            'update':u,'message':m})
                    except FileExistsError:
                        if not _valid_stop(_read(fd,'STOPPED.json')):
                            return False  # preserve malformed/partial marker
                    return True
                finally:
                    os.close(fd)
            finally:
                os.close(parent)
        except Exception:
            return False  # local OFF never depends on persistence or log cap

    def _claim(self, u, m):
        parent=_dir(self.parent)
        try:
            # Exclusive directory is the cross-instance/process one-start latch.
            # Even a failure before CLAIM completion leaves a permanently spent
            # partial directory; there is no automatic repair/removal/resume.
            os.mkdir(LATCH,0o700,dir_fd=parent)
            self.used=True
            os.fsync(parent)
            fd=os.open(LATCH,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=parent)
            try:
                _save(fd,'CLAIM.json',{'schema':'maez.telegram.attended.once.v1',
                    'update':u,'message':m,'source':OWNER_CHANNEL})
            finally:
                os.close(fd)
            self.last_update,self.last_message=u,m
        finally:
            os.close(parent)

    def _consume(self, u, m):
        if m<=self.last_message or (self.mode in {'ACTIVE','STARTING'} and u<=self.last_update):
            return False
        parent=_dir(self.parent)
        try:
            fd=os.open(LATCH,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=parent)
            try:
                info=os.fstat(fd)
                if info.st_uid!=os.getuid() or stat.S_IMODE(info.st_mode)!=0o700 or len(os.listdir(fd))>=257:
                    raise ValueError('LATCH_OWNER_MODE_CAP')
                _save(fd,f'E_{u}_{m}.json',{'update':u,'message':m})
            finally:
                os.close(fd)
            self.last_update,self.last_message=max(self.last_update,u),m
            return True
        finally:
            os.close(parent)

    async def _api(self, op, data):
        try:
            body,code = await asyncio.to_thread(self.native.owner_http,self.daemon,op,data,
                self.run_native,owner_channel=OWNER_CHANNEL)
            if type(body) is not dict or type(code) is not int:
                raise ValueError('COORDINATOR_SHAPE')
            return body,code
        except Exception:
            return {'status':'TELEGRAM_COORDINATOR_UNKNOWN'},503

    async def _halt(self, mode='UNKNOWN'):
        if self.session is None and self.mode=='STARTING':
            binding=getattr(self.daemon,'_attended_workbench_trial',None)
            sid=getattr(binding,'session_id',None)
            if (getattr(binding,'owner_channel',None)==OWNER_CHANNEL
                    and type(sid) is str and HEX32.fullmatch(sid)):
                self.session=sid  # local origin-bound cancellation only, not replay
        self.mode=mode
        self.epoch+=1
        task=self.poll_task
        if task is not None and task is not asyncio.current_task() and not task.done():
            task.cancel()
        if self._binding() is not None:
            await self._api('stop',{'session':self.session})

    async def _send(self, text, *, model_reply=False):
        # One existing Telegram egress invocation, plain text, no transport
        # retry. An ACK loss never authorizes another native turn.
        try:
            # Telegram counts UTF-16 units; astral text must not double a
            # codepoint-only cap. Never split a surrogate pair.
            text=text.encode('utf-16-le')[:6000].decode('utf-16-le','ignore')
            await asyncio.wait_for(self.adapter._attended_send_once(
                str(self.owner),text,model_reply=model_reply),4)
            return True
        except Exception:
            if self.mode!='OFF':
                await self._halt()
            return False

    def _busy(self):
        return any(bool(getattr(self.adapter,name,{})) for name in (
            '_active_sessions','_pending_text_batches','_pending_photo_batches','_media_group_events',
            '_pending_text_batch_tasks','_pending_photo_batch_tasks','_media_group_tasks','_pending_messages'))

    async def handle(self, update):
        """True means consume at the actual raw Telegram callback boundary."""
        msg=getattr(update,'message',None)
        query=getattr(update,'callback_query',None)
        if msg is None:
            # Existing callback approval/model picker is not a trial control.
            # Suppress the owner's callbacks while trial authority is bound.
            caller=getattr(getattr(query,'from_user',None),'id',None)
            if query is not None and self.owner is not None and type(caller) is int and caller==self.owner:
                async with self.lock:
                    self._load()
                    return self.mode!='OFF'
            return False
        text=getattr(msg,'text',None)
        word=text.split()[0].lower() if type(text) is str and text.split() else ''
        command=word.startswith('/maez_trial')
        uid=getattr(getattr(msg,'from_user',None),'id',None)
        chat=getattr(msg,'chat',None)
        # No int(str(...)) coercion, wildcard/usernames or fallback chat identity.
        owner=self.owner is not None and type(uid) is int and uid==self.owner
        if not owner:
            return command  # trial command never falls into a nonowner LLM
        direct=(getattr(chat,'type',None)=='private' and type(getattr(chat,'id',None)) is int
            and chat.id==self.owner and not getattr(msg.from_user,'is_bot',True)
            and not getattr(msg,'sender_chat',None) and not getattr(msg,'via_bot',None)
            and getattr(msg,'message_thread_id',None) is None
            and not any(getattr(msg,k,None) for k in ('forward_origin','forward_date',
                'forward_from','forward_from_chat','forward_sender_name','is_automatic_forward')))
        if not direct:
            return command or self.mode!='OFF'
        async with self.lock:
            self._load()
            u,m=getattr(update,'update_id',None),getattr(msg,'message_id',None)
            if not _numeric(u) or not _numeric(m):
                return command or self.mode!='OFF'
            if self.used and (m<=self.last_message or
                    (self.mode in {'ACTIVE','STARTING'} and u<=self.last_update
                        and word!='/maez_trial_stop')):
                return True  # includes late duplicates after Stop / process restart
            if not command and self.mode=='OFF':
                return False
            date=getattr(msg,'date',None)
            try:
                fresh=type(date) is datetime and date.tzinfo is not None and -5<=(datetime.now(timezone.utc)-date).total_seconds()<=60
            except Exception:
                fresh=False
            if not fresh:
                await self._send('Stale or unverified Telegram update held; no trial action was submitted.')
                return True
            # Never interpret command arguments, bot suffixes or attachments as
            # authority. Exact commands are intentional owner operations only.
            if command and text!=word:
                await self._send('Use the exact trial command without arguments or forwarded content.')
                return True
            if word=='/maez_trial_stop':
                # Stop is a local routing/cancellation boundary BEFORE any
                # fallible ledger write, including at the original log cap.
                self.last_update,self.last_message=max(self.last_update,u),max(self.last_message,m)
                await self._halt('OFF')
                persisted=self._persist_stop(u,m)
                await self._send('Trial routing stopped; evidence retained. Fresh normal chat resumes. '
                    'Physical model termination is UNKNOWN. '+
                    ('This trial cannot be started again.' if persisted else
                     'Stop not persisted; a later restart may require Stop again. No automatic retry.'))
                return True
            if word=='/maez_trial_start':
                if getattr(self.native, 'BROAD_READ_ACTIVATION_HOLD', True):
                    await self._send('Broad file access is not enabled yet. Your trial has not started.')
                    return True
                if self.unavailable:
                    await self._send('trial state unavailable; Start refused. Ordinary chat remains available after Stop.')
                    return True
                if self.used or self.mode!='OFF' or getattr(self.daemon,'_attended_workbench_trial',None) is not None:
                    await self._send('This trial has already started or ended. It cannot be started again.')
                    return True
                if self._busy():
                    await self._send('A normal Telegram turn or buffered input is still active. Trial did not start.')
                    return True
                try:
                    self._claim(u,m)
                except Exception:
                    self.used=True; self.mode='RECOVERY_HOLD'
                    await self._send('Start could not be confirmed. It will not retry. Use /maez_trial_stop to return to normal chat.')
                    return True
                self.mode='STARTING'
                body,code=await self._api('start',{'scope':self.native.SCOPE,
                    'admission_ref':'Rohit owner-attended Telegram start; scoped M6 trial approval.',
                    'predecessor':None,
                    'host_disposition':'OWNER_EXPLICITLY_ACCEPTS_UNKNOWN_COVERAGE_FOR_THIS_900S_SESSION',
                    'recording_mode':self.native.RECORDING_MODE})
                sid=body.get('session') if type(body) is dict else None
                if code!=200 or body.get('status')!='ATTENDED_BOUND' or type(sid) is not str or not HEX32.fullmatch(sid):
                    await self._halt()
                    await self._send('Start outcome HOLD/UNKNOWN. No second start or model retry; use /maez_trial_stop.')
                    return True
                self.session=sid; self.mode='ACTIVE'
                await self._send('Broad local filesystem READ ONLY under existing OS permissions: 900s, at most 16 model submissions, 512 tokens each, '
                    '20 file and note actions, and 256KiB observed. Plain text now goes to this trial. Quiet/refusal are valid. '
                    '/maez_trial_status or /maez_trial_stop anytime. No shell, web, file writes or attachments. '
                    'Owner file changes without native edit witness remain unverified as independent causes.')
                return True
            if self.used and self.mode!='OFF':
                try:
                    if not self._consume(u,m): return True
                except Exception:
                    await self._halt('RECOVERY_HOLD')
                    await self._send('Replay metadata failed: HOLD; no model resubmission.')
                    return True
            if word=='/maez_trial_status':
                binding=self._binding()
                if binding is not None and not binding.closed and binding.clock()>=binding.deadline:
                    await self._halt('ENDED')
                if binding is not None:
                    await self._send(f'Trial {self.mode}; native closed={bool(binding.closed)}; '
                        f'model submissions={binding.submissions}/16, file and note actions={binding.operations}/20, '
                        f'observed={binding.observed_bytes}/262144 bytes. No automatic continuation. '
                        'Use /maez_trial_stop to return to normal chat.')
                else:
                    await self._send('Trial '+self.mode+'; '+('This trial cannot be started again.' if self.used else 'Trial is off.')+
                        ' Start is explicit; status never calls a model.')
                return True
            if self.mode!='ACTIVE':
                await self._send('Trial '+self.mode+'. No model action submitted; use /maez_trial_stop for normal chat.')
                return True
            if command or word.startswith('/') or type(text) is not str or not text.strip():
                await self._send('Trial accepts plain text, status or stop only. No attachment/command tool grants.')
                return True
            if self.ticket is not None:
                await self._send('One trial turn is pending. This text was not queued or submitted; Stop remains available.')
                return True
            binding=self._binding()
            if binding is None or binding.closed or binding.clock()>=binding.deadline:
                await self._halt('ENDED')
                await self._send('Trial closed or expired. No further model submission; use /maez_trial_stop.')
                return True
            body,code=await self._api('turn',{'session':self.session,'text':text})
            if code==200 and body.get('status')=='S4_BOUNDARY_RETURNED':
                self.mode='ENDED'
                reply=body.get('reply')
                await self._send(reply if type(reply) is str else 'Native care boundary returned.',model_reply=True)
                return True
            ticket=body.get('turn') if type(body) is dict else None
            if code!=202 or body.get('status')!='TURN_QUEUED' or type(ticket) is not str or not HEX32.fullmatch(ticket):
                await self._halt()
                await self._send('Turn outcome HOLD/UNKNOWN. Nothing will be resubmitted. Use /maez_trial_stop.')
                return True
            self.ticket=ticket
            self.poll_task=asyncio.create_task(self._poll(self.epoch,ticket))
            return True

    async def _poll(self, epoch, ticket):
        try:
            while epoch==self.epoch and self.mode=='ACTIVE':
                binding=self._binding()
                if binding is None or binding.clock()>=binding.deadline:
                    await self._halt('ENDED')
                    await self._send('Trial expired; no result replay or model retry. Use /maez_trial_stop.')
                    return
                body,code=await self._api('result',{'session':self.session,'turn':ticket})
                if epoch!=self.epoch: return
                if (code==202 and body.get('status')=='TURN_RUNNING' and body.get('turn')==ticket
                        and body.get('session_closed') is False):
                    await asyncio.sleep(1)
                    continue
                async with self.lock:
                    if epoch!=self.epoch: return
                    self.ticket=None
                    if (code!=200 or body.get('turn')!=ticket or body.get('status')!='RETURNED'
                            or type(body.get('transcript')) is not str or type(body.get('session_closed')) is not bool):
                        await self._halt()
                        await self._send('Native turn held/unknown. No model retry; use /maez_trial_stop.')
                        return
                    if body['session_closed']: self.mode='ENDED'
                    text=body['transcript']
                    suffix='\n[Reply truncated for Telegram; no model follow-up.]' if len(text)>2800 else ''
                    await self._send((text[:2800]+suffix) if text.strip() else
                        '[Native turn returned quietly; no action or lesson inferred.]',model_reply=bool(text.strip()))
                    return
        except asyncio.CancelledError:
            return
        except Exception:
            await self._halt()
            await self._send('Result delivery UNKNOWN. No retry or second model call. Use /maez_trial_stop.')

    async def shutdown(self):
        # Adapter disconnect is terminal. Do not restore/renew budgets or send.
        await self._halt('RECOVERY_HOLD' if self.used else 'OFF')
        task=self.poll_task
        if task is not None and task is not asyncio.current_task():
            await asyncio.gather(task,return_exceptions=True)
