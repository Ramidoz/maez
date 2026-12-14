"""Trusted deployment-selected bindings. No request/HTTP/tool-supplied authority.

Disabled in this package. No config/auth/private store read at import. The owner
must approve the literal root+inode and enablement in a later exact live scope.
Owner endpoints use strict local owner-cookie and managed-channel checks;
local disable is OS-account reduction only. Neither is a model tool.
"""
from contextlib import contextmanager
import os
from core.actions.inspection_scope import InspectionScope
from core.actions.workspace_lease import Store,Refused,POLICY_HASH,request_scope

ENABLED = True
OWNER_LOCAL_UID = 1000
SOURCE_ROOTS = ('/home/rohit/maez/core','/home/rohit/maez/daemon',
                '/home/rohit/maez/scripts','/home/rohit/maez/skills')
WORKSPACE_ROOT = '/home/rohit/maez-workspace'
WORKSPACE_IDENTITY = (66307, 17444164)
OWNER_TELEGRAM_USER_ID = 6727062247
OWNER_TELEGRAM_CHAT_ID = 6727062247

def web_scope():
    if not ENABLED:return None
    inspection=InspectionScope(SOURCE_ROOTS)
    status='UNSELECTED'
    store=None
    if WORKSPACE_ROOT is not None:
        try:
            if WORKSPACE_IDENTITY is None:raise Refused('host root identity not selected')
            store=Store(WORKSPACE_ROOT,WORKSPACE_IDENTITY)
            fd=store._root()
            os.close(fd)
            status='BOUND_NOT_AUTHORIZATION'
        except (OSError,ValueError,TypeError,Refused):
            store=None;status='UNAVAILABLE_BINDING'
    return {'inspection':inspection,'store':store,'workspace_status':status}

def _owner_store():
    if os.getuid()!=OWNER_LOCAL_UID:raise Refused('local OS owner required')
    scope=web_scope()
    if not scope or scope['store'] is None:raise Refused('host workspace disabled/unselected')
    return scope['store']

def enrollment_request():
    store=_owner_store()
    params={'workspace_id':'personal','policy_sha256':POLICY_HASH,
            'root':str(store.root),'root_identity':list(store.identity)}
    text=(f'Create ONE revocable 30-day text workspace at {store.root}; '
          f'root identity {store.identity}; policy SHA256 {POLICY_HASH}. '
          '50 files; 64 KiB/file; 1 MiB total including retained versions and control reserve. '
          'Create/read/edit owned .txt only; no deletion, execution, shell, network or self-modification. '
          'This request is NOT approval. Genuine founder-bound S7/WebAuthn and existing voice/card flow remain required.')
    return params,text

def initiate_owner_card(pipeline,*,owner_user_id,owner_chat_id=None):
    # Only a trusted owner-local adapter may call this; a username is not proof.
    # Even a same-UID scripted request cannot turn this into a lease: S7 still gates.
    params,text=enrollment_request()
    return pipeline.handle_action(action='workspace_lease_create',params=params,
        reason=text,user_id=owner_user_id,chat_id=owner_chat_id,channel='owner_local')

def disable_owner_local():
    # OS-account authenticated, reduction only; no claim of WebAuthn presence.
    # Revocation must not depend on feature enablement or inspection health.
    if os.getuid()!=OWNER_LOCAL_UID:raise Refused('local OS owner required')
    if WORKSPACE_ROOT is None or WORKSPACE_IDENTITY is None:
        raise Refused('host workspace root/identity unselected')
    return Store(WORKSPACE_ROOT,WORKSPACE_IDENTITY).disable_owner_local()

@contextmanager
def owner_execution_scope(action,params):
    if action not in ('workspace_lease_create','workspace_lease_revoke'):
        yield;return
    scope=web_scope()
    if not scope or scope['store'] is None:raise Refused('trusted host scope absent')
    store=scope['store']
    if params.get('root')!=str(store.root) or params.get('root_identity')!=list(store.identity):
        raise Refused('card root differs from trusted host binding')
    with request_scope(inspection=scope['inspection'],store=scope['store']):yield


def owner_inbound_scope(surface,raw):
    """Only raw Telegram sender/chat from the authenticated transport descriptor.
    No normalized/fallback username, owner label, prompt or tool argument grants it.
    Host must separately pin BOTH owner IDs. Same-process Python is trusted.
    """
    if not ENABLED or surface != 'telegram_surface':return None
    if OWNER_TELEGRAM_USER_ID is None or OWNER_TELEGRAM_CHAT_ID is None:return None
    def value(obj,key):return obj.get(key) if isinstance(obj,dict) else getattr(obj,key,None)
    msg=value(raw,'message') or raw
    if msg is None or not isinstance(value(msg,'text'),str) or not value(msg,'text').strip():return None
    if any(value(msg,k) for k in ('voice','audio','photo','video','document','sticker')):return None
    if any(value(msg,k) for k in ('forward_origin','forward_from','forward_date','via_bot','edit_date')) or value(raw,'edited_message'):return None
    sender=value(value(msg,'from_user'),'id');chat=value(value(msg,'chat'),'id')
    if type(sender) not in (str,int) or type(chat) not in (str,int):return None
    if str(sender)!=str(OWNER_TELEGRAM_USER_ID) or str(chat)!=str(OWNER_TELEGRAM_CHAT_ID):return None
    return web_scope()


def owner_operation(operation,pipeline):
    """Caller must be strict owner-cookie + loopback + internal-channel gated.
    Request initiates an existing card; disable ONLY reduces authority. No retry.
    """
    try:
        if operation=='request':
            if pipeline is None:raise Refused('pipeline unavailable')
            params,text=enrollment_request()
            result=initiate_owner_card(pipeline,owner_user_id='owner')
            card=getattr(result,'card',None)
            status=getattr(getattr(result,'status',None),'value','unavailable')
            return {'ok':bool(card) and status in ('pending_approval','pending_dialog'),
                    'status':status,'request_id':getattr(card,'request_id',None),
                    'visible_scope':text,'params':params,'approval':False}
        if operation=='disable':
            result=disable_owner_local()
            return {'ok':True,'status':'DISABLED','result':result,'approval':False}
        raise Refused('closed owner operation')
    except (Refused,OSError) as e:
        return {'ok':False,'status':'BUSY' if 'BUSY' in str(e) else 'REFUSED',
                'reason':str(e),'approval':False}


def owner_local_cli(argv):
    """Offline reduction-only adapter. No enrollment, reset, or authority expansion."""
    if argv!=['disable']:return {'ok':False,'status':'REFUSED','reason':'disable only'},2
    result=owner_operation('disable',None)
    return result,0 if result['ok'] else 75 if result['status']=='BUSY' else 3


if __name__=='__main__':
    import json,sys
    result,code=owner_local_cli(sys.argv[1:])
    print(json.dumps(result,sort_keys=True))
    raise SystemExit(code)
