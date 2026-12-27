"""Opt-in read aperture and NON-AUTHORIZING proposed workspace-lease checks.

No enrollment, policy store, S7 token, dispatcher, normal memory or provider access.
Trusted host code supplies roots; a tool request cannot expand them. A name denylist
alone is not a privacy boundary: explicit roots and owner exclusions are required.
"""
import fnmatch
import hashlib
import math
import os
from pathlib import Path
import re
import stat

from core.infra.bounded_text import PLANNER_EVIDENCE_BUDGET

UNSET = object()


class ScopeRefused(PermissionError):
    pass

_PRIVATE = frozenset({'.ssh','.aws','.gnupg','.config','.local','.mozilla',
    'browser','browsers','credentials','secrets','config','logs','.git','__pycache__',
    'identity','biography','private','private_history','history','conversations','sessions'})

def _private(name):
    n=name.casefold()
    return (n in _PRIVATE or n == '.env' or n.startswith(('.env.', 'credentials.', 'secrets.', 'identity.'))
            or n.endswith(('.env', '.pem', '.key', '.p12', '.pfx')))

def _absolute(path):
    p=Path(path)
    if not p.is_absolute() or '..' in p.parts or any(x=='~' for x in p.parts):
        raise ScopeRefused('absolute non-traversing path required')
    return p

def _directory_fd(path):
    """Open a host-selected stable root; reject existing symlink ancestors.

    Ancestor metadata check + final O_NOFOLLOW is not atomic against hostile
    ancestor renames. Owner-controlled stable ancestors are a prerequisite.
    Descendant traversal uses anchored directory descriptors and O_NOFOLLOW.
    """
    p=_absolute(path)
    for ancestor in (p,*p.parents):
        if ancestor.is_symlink():raise ScopeRefused('symlink ancestor')
    return os.open(p,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC)

def validate_content(query, offset=0, limit=20):
    if (type(query) is not str or not 1 <= len(query) <= 128
            or not query.strip() or not query.isprintable()):
        raise ValueError("content_query must be a nonblank literal of at most 128 characters")
    if type(offset) is not int or not 0 <= offset <= 2**31 or type(limit) is not int or limit < 1:
        raise ValueError("invalid content search offset or limit")


class InspectionScope:
    def __init__(self,roots,*,excluded=(),max_bytes=1048576):
        if not roots or type(max_bytes) is not int or not 1<=max_bytes<=1048576:
            raise ScopeRefused('explicit bounded roots required')
        self.roots=tuple(_absolute(x) for x in roots)
        if any(_private(part) for root in self.roots for part in root.parts) or any('memory' in root.parts and not any(root.parts[i:i+2]==('core','memory') for i in range(len(root.parts)-1)) for root in self.roots):
            raise ScopeRefused('private root or ancestor excluded')
        self.excluded=tuple(_absolute(x) for x in excluded)
        self.max_bytes=max_bytes
        self.identities={}
        for p in self.roots:
            fd=_directory_fd(p)
            try:
                s=os.fstat(fd);self.identities[str(p)]=(s.st_dev,s.st_ino)
            finally:os.close(fd)
    def _locate(self,path):
        p=_absolute(path)
        if any(p.is_relative_to(x) for x in self.excluded):raise ScopeRefused('excluded subtree')
        matches=[r for r in self.roots if p.is_relative_to(r)]
        if not matches:raise ScopeRefused('outside explicit readable roots')
        root=max(matches,key=lambda x:len(x.parts));parts=p.relative_to(root).parts
        if any(_private(x) for x in parts):raise ScopeRefused('private name excluded')
        for i,x in enumerate(p.parts):
            if x.casefold()=='memory' and (i==0 or p.parts[i-1]!='core'):
                raise ScopeRefused('runtime memory excluded; core/memory source is distinct')
        return p,root,parts
    def _open(self,path,*,directory=False):
        p,root,parts=self._locate(path)
        fd=None
        try:
            fd=_directory_fd(root);s=os.fstat(fd)
            if (s.st_dev,s.st_ino)!=self.identities[str(root)]:raise ScopeRefused('root identity changed')
            for i,name in enumerate(parts):
                is_dir=i<len(parts)-1 or directory
                flags=os.O_RDONLY|os.O_NOFOLLOW|os.O_CLOEXEC|os.O_NONBLOCK
                if is_dir:flags|=os.O_DIRECTORY
                new=os.open(name,flags,dir_fd=fd);os.close(fd);fd=new
            s=os.fstat(fd)
            if directory:
                if not stat.S_ISDIR(s.st_mode):raise ScopeRefused('not directory')
            elif not stat.S_ISREG(s.st_mode) or s.st_nlink!=1 or s.st_size>self.max_bytes:
                raise ScopeRefused('not bounded single-link regular file')
            out=fd;fd=None;return out
        except OSError as e:
            raise ScopeRefused('path refused or unavailable') from e
        finally:
            if fd is not None:os.close(fd)
    def read_text(self,path):
        fd=self._open(path)
        try:
            with os.fdopen(fd,'rb') as f:
                data=f.read(self.max_bytes+1)
            if len(data)>self.max_bytes:raise ScopeRefused('file grew beyond aperture')
            return data.decode('utf-8')
        except UnicodeError as e:raise ScopeRefused('not UTF8 text') from e

    def files(self, pattern, directory, *, for_content=False):
        """Reuse the descriptor walk for filename, literal and test-reference scans."""
        if not isinstance(pattern,str) or len(pattern)>128 or '/' in pattern or '\\' in pattern:
            raise ScopeRefused('basename pattern only')
        # Entries include directories and excluded names. Content search also
        # has an independent aggregate byte budget across all selected roots.
        entry_limit = 4096 if for_content else 256
        matches=[];seen=0;limited=False
        first=self._open(directory,directory=True)
        def walk(fd,path,depth):
            nonlocal seen,limited
            # Scope-limited enumeration; output never asserts global absence.
            with os.scandir(fd) as it:
                for item in it:
                    seen+=1
                    if seen>entry_limit:limited=True;return
                    if _private(item.name):continue
                    child=path/item.name
                    try:
                        self._locate(child)
                        s=item.stat(follow_symlinks=False)
                        if stat.S_ISDIR(s.st_mode):
                            if depth>=5:limited=True;continue
                            n=os.open(item.name,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC,dir_fd=fd)
                            try:walk(n,child,depth+1)
                            finally:os.close(n)
                        elif stat.S_ISREG(s.st_mode) and s.st_nlink==1 and s.st_size<=self.max_bytes and fnmatch.fnmatchcase(item.name,pattern):matches.append(str(child))
                    except ScopeRefused:
                        continue  # deliberately outside the selected scope
                    except OSError:
                        limited = True
        try:walk(first,_absolute(directory),0)
        finally:os.close(first)
        return sorted(matches), limited

    def relative(self, path):
        p, root, _ = self._locate(path)
        parent = root.parent.parent if root.parts[-2:] == ('docs', 'maez_manual') else root.parent
        return str(p.relative_to(parent))

    def search(self, pattern, directory, offset=0, limit=20, *, content_query=UNSET):
        if content_query is not UNSET:
            return self._content(pattern, directory, offset, limit, content_query)
        start=max(0,int(offset));page=max(1,min(int(limit),50))
        matches,limited = self.files(pattern,directory)
        window=matches[start:start+page];kept=[];used=0
        for name in window:
            if used + len(name) + 1 > PLANNER_EVIDENCE_BUDGET - 240:break
            kept.append(name);used+=len(name)+1
        end=start+len(kept)
        return (f'[SEARCH COVERAGE] scope_only=true observed_matches={len(matches)} returned={len(kept)} offset={start} '
                f'truncated={str(limited or start>0 or end<len(matches)).lower()} enumeration_complete={str(not limited).lower()} '
                'excluded_content_not_assessed=true\n'+'\n'.join(kept))

    def _content(self, pattern, directory, offset, limit, query):
        validate_content(query, offset, limit)
        limit = min(limit, 50)
        paths, limited = [], False
        for root in self.roots if directory == "" else (directory,):
            entries, partial = self.files(pattern, root, for_content=True)
            paths.extend(entries)
            limited |= partial
        matches = used = 0
        kept = []
        remaining = 16 * 1024 * 1024
        for path in sorted(set(paths)):
            rel = self.relative(path)
            if not rel.isprintable() or len(rel) > 512:
                limited = True
                continue
            # Keep hits provisional until the entire file passes UTF-8 and size checks.
            prior = matches, used, len(kept)
            try:
                with os.fdopen(self._open(path), encoding="utf-8", newline="") as stream:
                    size = os.fstat(stream.fileno()).st_size
                    remaining -= size
                    if remaining < 0:
                        limited = True
                        break
                    number = 0
                    while line := stream.readline(size + 1):
                        number += 1
                        size -= len(line.encode())
                        if size < 0:
                            raise ScopeRefused("source grew during search")
                        if "\x00" in line:
                            raise ScopeRefused("binary content")
                        pos = line.find(query)
                        if pos < 0:
                            continue
                        matches += 1
                        # Only a contiguous prefix can be resumed with offset + returned.
                        if matches != offset + len(kept) + 1 or len(kept) >= limit:
                            continue
                        left = max(0, pos - 48)
                        snippet = line[left:left + 220].strip()
                        hit = f"{rel}:{number}: {snippet}"
                        if used + len(hit) + 1 <= PLANNER_EVIDENCE_BUDGET - 240:
                            kept.append(hit)
                            used += len(hit) + 1
                    if size:
                        raise ScopeRefused("source shrank during search")
            except (OSError, UnicodeError):
                matches, used, count = prior
                del kept[count:]
                limited = True
        partial = limited or offset > 0 or len(kept) < matches
        return (f"[SEARCH COVERAGE] scope_only=true observed_matches={matches} returned={len(kept)} "
                f"offset={offset} limit={limit} truncated={str(partial).lower()} "
                f"enumeration_complete={str(not limited).lower()} excluded_content_not_assessed=true\n"
                + "\n".join(kept))

    def observe(self,operation,target,*,facts=None):
        # No live collector; host must supply already-authorized technical metadata.
        if operation!='service_status' or facts is None:raise ScopeRefused('metadata only; no sensor invoked')
        allowed={'ActiveState','SubState','MainPID','NRestarts','Result'}
        result={k:v for k,v in facts.items() if k in allowed and isinstance(v,(str,int,bool))}
        result['observation_kind']='SUPPLIED_METADATA_NOT_SENSOR_CALL'
        return result

def assess_lease(load_proposal,approved_parent,action,name,content,now):
    """Evaluate proposed restrictions afresh. NEVER authority, even when eligible.

    The loader is a trusted-injection seam in this prototype, not authenticated
    enrollment. No live lease loader exists. No S7 artifact is minted or consumed.
    """
    base={'authorized':False,'native_work_class':'routine_custody' if action=='read' else 'destructive_user_action'}
    try:
        p=load_proposal()
        if not isinstance(p,dict) or p.get('schema')!='workspace_lease_proposal.v1':raise ScopeRefused('missing proposal')
        if p.get('revoked') is not False:raise ScopeRefused('revoked or unspecified')
        for key in ('issued_at','expires_at'):
            if type(p.get(key)) not in (int,float) or not math.isfinite(p[key]):raise ScopeRefused('invalid time')
        if type(now) not in (int,float) or not math.isfinite(now) or not p['issued_at']<=now<p['expires_at'] or not 0<p['expires_at']-p['issued_at']<=30*86400:raise ScopeRefused('outside proposed time window')
        if type(p.get('revision')) is not int or p['revision']<1:raise ScopeRefused('missing revision')
        if action not in ('create','read','edit'):raise ScopeRefused('operation excluded')
        if not isinstance(name,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,64}\.txt',name):raise ScopeRefused('plain text name only')
        if not isinstance(content,str) or '\x00' in content:raise ScopeRefused('text only')
        parent=_absolute(approved_parent);root=_absolute(p['root'])
        if root==parent or not root.is_relative_to(parent):raise ScopeRefused('workspace not in owner-selected parent')
        fd=_directory_fd(root)
        try:
            st=os.fstat(fd)
            if (st.st_dev,st.st_ino,st.st_uid)!=(p['root_dev'],p['root_ino'],p['uid']) or st.st_uid!=os.getuid() or stat.S_IMODE(st.st_mode)!=0o700:raise ScopeRefused('workspace identity/mode mismatch')
        finally:os.close(fd)
        maxima={'max_files':50,'max_file_bytes':65536,'max_total_bytes':1048576}
        if any(type(p.get(k)) is not int or not 1<=p[k]<=cap for k,cap in maxima.items()):raise ScopeRefused('invalid quotas')
        owned=p.get('owned');scope=InspectionScope([root],max_bytes=p['max_file_bytes']);sizes={}
        if not isinstance(owned,dict):raise ScopeRefused('missing ownership manifest')
        # Budget checks cannot treat unknown files as free space or automatically owned.
        for entry in root.iterdir():
            if len(sizes)>=p['max_files']:raise ScopeRefused('file count exceeded')
            if entry.name not in owned or not re.fullmatch(r'[A-Za-z0-9_-]{1,64}\.txt',entry.name):raise ScopeRefused('unowned workspace member')
            text=scope.read_text(entry);s=entry.stat(follow_symlinks=False)
            if s.st_mode&0o111 or hashlib.sha256(text.encode()).hexdigest()!=owned[entry.name]:raise ScopeRefused('executable or ownership hash mismatch')
            sizes[entry.name]=s.st_size
        if set(sizes)!=set(owned):raise ScopeRefused('missing owned member')
        exists=name in sizes
        if action=='create' and exists or action in ('edit','read') and not exists:raise ScopeRefused('ownership/precondition mismatch')
        length=len(content.encode()) if action!='read' else sizes[name]
        if length>p['max_file_bytes'] or sum(sizes.values())-sizes.get(name,0)+length>p['max_total_bytes'] or len(sizes)+(not exists)>p['max_files']:raise ScopeRefused('quota exceeded')
        return dict(base,status='ELIGIBLE_NOT_AUTHORIZED',proposal_revision=p['revision'],scope_digest=hashlib.sha256(repr(sorted(p.items())).encode()).hexdigest(),requires='OWNER_POLICY_SELECTION_AND_AUTHENTIC_ENROLLMENT; unchanged S7 for dispatch')
    except (OSError,ValueError,TypeError,KeyError) as e:
        return dict(base,status='REFUSED',reason=str(e))
