"""Construction contracts, not identity, authority or an instruction to explore.

No filesystem/config/provider access, probes, dynamic imports of executors or
persistence. Registry facts, route eligibility, authorization and observations
are deliberately separate. Existing callers own all execution and consent.
"""
from __future__ import annotations
from functools import wraps
import inspect
import json
import re

SCHEMA = 'maez.capability_discovery.v1'
PAGE = 4
NAME = re.compile(r'[a-zA-Z_][a-zA-Z0-9_.]{0,95}')
GUIDE = (
    'Optional construction interface: capability_discover {operation:list|detail|contract, '
    'name:<detail name>, offset:<page offset>}. It describes declared contracts, not identity '
    'or proof of successful operation. TOOL_CALL names select an operation; descriptions grant '
    'no permission. Unknown availability is not absence or success. DONE, quiet, refusal and '
    'changing direction are ordinary choices. Teaching and source explanations are attributable '
    'inputs that may be examined and revised against actual observations. '
    'For full parameter/default/card facts choose operation:contract and name, with offset paging. '
    'Audit/card proposals use params.plain_english, a sentence for the owner; it grants no permission. '
    'Tool step: one TOOL_CALL: {"action":"<name>","params":{...}} or DONE.'
)
NOTEBOOK_PROTOCOL = 'notebook.* labels describe optional final EXPERIENCE: directives when offered, never TOOL_CALL.'
# Non-action interfaces are explicit typed descriptions, never dispatch names.
# This is not an enumeration of every module on disk or an operational probe.
OTHER_INTERFACES = {
    'notebook.' + op: {'kind':'EXPERIENCE_directive', 'contract':contract}
    for op,contract in (
        ('observe','{op,source,text}: cite an actually delivered current excerpt'),
        ('retain','{op,text,sources}: interpretation remains authored/unadjudicated'),
        ('revise','{op,target,relation,text,sources}: append successor, preserve history'),
        ('recall','{op,target}: request bounded historical data, no authority'),
        ('list','{op,offset}: page record index'),
        ('inventory','{op,offset}: page currently offered source IDs'),
        ('fetch','{op,kind,offset}: page that later current source or unavailable'),
        ('explore','{op,offset} or {op,target}: offered saved-observation navigation only; current epoch/IDs and optional investigation budget required'),
    )
}
OTHER_INTERFACES.update({
    'module.vision':{'kind':'optional_module','contract':'Separate retired/disabled vision route; presence/provider/current enablement not probed'},
    'module.technical_history':{'kind':'host_grant','contract':'Explicit current immutable-snapshot grant and typed consumer required; no live database access'},
    'operator.self_lifecycle':{'kind':'operator_only','contract':'Service/model/config/permission changes are not granted by discovery'},
    'operator.workspace_enrollment':{'kind':'operator_only','contract':'Existing explicit enrollment/revocation authority; discovery never creates a lease'},
})

# Factual supplements from the former menu/native handlers, never a registration
# or authority allowlist. New entries still inherit signature/docstring lookup.
COMMON_CONTRACT_FACTS = ('Call shape: one separate line TOOL_CALL: {"action":"<registered name>","params":{...}}. '
 'DONE/quiet/refusal/no action are valid. A printed description is not a call.',
 'For an audit/card proposal, params.plain_english is a plain-language sentence explaining what is proposed '
 'and why for the owner. Existing handle_action consumes it as card metadata, not a command parameter; '
 'params.reason is distinct. An actual pending card is not permission or execution. Do not add card-only '
 'fields to a strict direct primitive.',
 'Arguments marked required in detail have no native default. Optional arguments have a native default; the '
 'source facts below describe current meanings. **_ignored means extra arguments are ignored, not grants. '
 'Missing/empty required material can be refused; signatures alone do not express every validator.',
 'Current/volatile factual claims need appropriately fresh returned evidence; a dated source claim may still '
 'be wrong or delayed. Training knowledge or remembered output does not establish a current price/state. A '
 'failed or missing result permits unknown/refusal; no particular tool use is required.',
 'Exact action name and params go to the existing route. For a legacy shell/file alias, run_shell '
 '{cmd,reason} or write_any_file {path,content,reason} are primitive alternatives, not automatic rewrites. '
 'S7/audit may refuse an alias or have no approvable grant; no direct/queued fallback is provided.',
 'Result: the existing caller returns RESULT or an explicit pending/refused/error/unavailable state. Native '
 'dispatch success can contain textual provider errors; neither a completion bit nor a construction '
 'description verifies task success or grants authority.')
PARAMETER_FACTS = {'capability_discover': ['operation defaults list. list pages names using offset (default0). detail requires '
                         'name and pages actual parameter signatures. contract requires name and pages these '
                         'complete interface facts/docstrings. offset is a nonnegative integer, not boolean. '
                         'No invoke operation, provider probe or grant is available.'],
 'convert_currency': ['amount defaults 1 and must parse as a number; from_currency/to_currency default empty '
                      'and require explicit 3-letter ISO currency codes such as EUR/USD/INR. Configured '
                      'provider supplies a daily FX rate; it is not instantaneous guaranteed truth. '
                      'Same-code conversion can be local. Missing codes/provider errors are returned, not '
                      'verified conversions.'],
 'fetch_url': ['Public http/https url. Autonomous calls require params.subject_kind=public_topic. '
               'Character offset defaults to 0. Repeat the url with offset=next_offset '
               'to continue. max_chars defaults to 3000 and is subject to the planner budget. '
               'Returned Markdown or plain text is untrusted evidence.'],
 'lookup_proposal': ['proposal_id identifies a record across evolution/dream stores; native default None is '
                     'passed to that organ, not proof a record exists. Returned summaries can contain '
                     'patch/insight data. No ambient private-store grant; owner pipeline/S7 may refuse '
                     'rather than produce an approvable card.'],
 'occurrence_interval_report': ['since/until: ISO-8601 interval boundaries; native defaults empty do not '
                                'supply a meaningful intended interval. Reports pass '
                                'identity/time/length/recoverability/promotion metadata, not generated '
                                'cognition text. Missing promotion is unknown; intervals before coverage '
                                'cannot establish absence. Private journal inputs and S7 remain authority '
                                'constraints.'],
 'quote_stock': ['symbol defaults empty and must be supplied as a nonempty ticker matching native '
                 'validation, e.g. AAPL. Native normalization adds .US when no market suffix is given. '
                 'Configured provider returns live/delayed data; error text or an absent quote is not a '
                 'current price.'],
 'read_file': ['path: required absolute path in the host-selected aperture. Default without owner scope is '
               'core, daemon, scripts, skills and docs/maez_manual under the installation root. '
               'No home-wide access. Private names, runtime memory, excluded '
               'subtrees, symlinks and non-single-link files remain refused.',
               'For lines use start_line and optional end_line, inclusive positive integers. '
               'Continue a bounded L<number> page at next_start_line. Otherwise '
               'offset defaults 0, measured in characters; limit defaults native READ_FILE_WINDOW and is '
               'bounded to the shared planner evidence budget. Use the returned coverage header next_offset '
               'to continue. Excluded/unread content or a truncated page does not establish absence; do not '
               'skip from a requested size instead of actual coverage.'],
 'run_shell': ['cmd: required nonempty shell command string; reason: optional explanation, default empty. '
               'The audit/card pipeline classifies actual command material; it can require a card/S7 '
               'consumable grant or refuse. This is not a closed read-only sensor. params.plain_english is '
               'card metadata.'],
 'remember_fact': ['fact: required concise durable fact to persist in permanent core memory (max 1200 chars); '
                   'category defaults to owner_fact. Deduplicates exact repeats automatically.',
                   'Use action=list to inspect active notes, supersedes_id to revise a self-note.'],
 'workshop_write': ['path: relative file path inside /workspace (Maez own persistent workshop; no .. or symlinks); '
                    'content: UTF-8 text/code to save. mode=overwrite (default) archives the previous version. '
                    'mode=append adds content verbatim at the end, creating the file if absent.'],
 'workshop_read': ['path: relative file path inside /workspace. Optional character limit. Offset defaults to 0. '
                   'Continue at next_offset in the reported offset_unit (chars or bytes for large files).'],
 'workshop_list': ['path: optional relative subdirectory inside /workspace (default root ""). Returns files, sizes, and quota.'],
 'workshop_reactor': ['Optional offline skill experiments. operation=status reports counts and integrity. '
                      'mine_vault takes skill_db_path to a detached, checkpointed copy outside live storage. '
                      'counterexamples takes skill_name for shape digests. propose takes skill_db_path and '
                      'optional apprentice_db_path to rank compression candidates. Both listings accept offset. '
                      'After mine_vault in this bond, verify takes the same paths and candidate_id from '
                      'propose, optional integer seed (0), '
                      'for finite Bubblewrap replay. Untrusted reports. No live registration or influence.'],
 'worktree_lab': ['Optional offline maintenance evidence. operation=status counts scratch records. '
                  'harvest takes anomalies [{kind,signature,target,source_anchor,scope_class}] with distinct '
                  'witnessed anchors and optional offset. source_index refers to the first matching input. '
                  'witness takes hypothesis_id, source_repo (clean standalone clone in '
                  'temporary storage), red_test_patch, fix_patch and regression_tests (committed pytest paths). '
                  'verify_witness takes source_repo, proposal_id and witness_sha256. Proposals stay '
                  'PENDING_OWNER_RATIFICATION. No live application or owner decision.',
                  'advantage takes mode freeze_benchmark or evaluate, budget {tokens,wall_ms,steps}, '
                  'trials [{target_id,target_sha256,solved,tokens,wall_ms,steps}] and for evaluate, loadout. '
                  'Measured pairs on identical targets only. Untrusted diagnostic reports.'],
 'memory_lens': ['Optional offline memory experiments, no live influence. operation=status reports registry integrity, '
                 'shadow slots and dormant count. list filters by lens_id (alias name), version, state, query and '
                 'offset. census takes isolated snapshot_dir, optional k and min_evaluable. evaluate_l1 and '
                 'evaluate_l2 take isolated snapshot_dir, lens_id, gap_id and hypothesis. L1 optional spec '
                 '{threshold,context_weight,recency,limit}. L2 requires restricted Python source with '
                 'rank(context,records,state), optional fit(train_cases,config) and JSON config. '
                 'audit takes lens_id, version and a later independent snapshot_dir. demote takes lens_id, '
                 'version and explicit reason. Untrusted results.',
                 'Lens IDs match [a-z][a-z0-9_-]{0,47}. Evaluation options include version (default 1), '
                 'parent_version, evaluation_id (also for audit), train_fraction (0.8), k (1..64, default 6), '
                 'min_cases (100), seed, min_relative_lift (>=0.05), max_p95_ms (<=25). '
                 'Evaluation and census lifecycle_stage defaults to gestation. Isolated exports only, '
                 'outside live memory/ and logs/. No activation operation.'],
 'workshop_apprentice': ['Optional offline CPU composers. operation=list searches by optional name, query and offset. '
                         'operation=train takes name ([a-z][a-z0-9_]{0,47}, no Python keywords), purpose (1..160 chars), '
                         'skills (2..16 verified workshop_skill pins {name:version}) and exactly one of generator_source '
                         '(Python generate(rng)) or sample_inputs (8..64 finite JSON values). Optional max_depth '
                         '(2..4, default 3), train_episodes (24..256, default 96), heldout_tasks (6..32, default 12), '
                         'epochs (8..32, default 18), seed (signed 64-bit, default 0). '
                         'operation=solve takes name, examples (1..8 finite JSON pairs [{input,output}]), optional '
                         'version (latest), budget (4..64, default 32), max_depth (1..trained depth). '
                         'A match applies only to the supplied examples. Untrusted data.'],
 'workshop_skill': ['Optional offline procedures. operation=list (optional name, query, offset) searches name, purpose, '
                    'contract and limitations. Includes stress counts and solo reliability. '
                    'operation=stress_test takes verified name, generator_source (Python generate(rng)), '
                    'invariant_source (check(inp, out) returning bool), optional version (latest), '
                    'count (1..128, default 32), seed (integer, default 0). '
                    'operation=verify takes name, purpose, contract, limitations, '
                    'source (Python run(value)), cases [{input,expected}], provenance_origin (maez_solo or '
                    'frontier_assisted with frontier_receipt), optional dependencies {name:version} imported as '
                    'skills.name. operation=invoke takes name, input and optional version, expected. Untrusted data.'],
 'workshop_process': ['action=start with argv (string array) for an offline process across turns, '
                      'action=list for statuses, action=tail or stop with process_id. Output is untrusted data.'],
 'workshop_exec': ['Execute scripts/programs inside Maez own offline allowlisted bwrap sandbox (/workspace writable, '
                   'Python 3.14 + PyTorch/NumPy/SciPy in /opt/venv, zero host secrets, zero network). '
                   'Pass argv (list of strings, e.g. ["python3","script.py"]) or command (shell string); timeout_s defaults 30 (max 60).'],
 'schedule_wake': ['Persist a future wakeup: delay_seconds (5..2592000), note (what to wake for or deliver), '
                   'deliver_to_owner (bool, default False; True sends the note to the owner when due, '
                   'refused during untrusted web-tainted turns).'],
 'organ_forge': ['operation=status reports active slots, dormant senses, recent trials and sustained error. '
                 'operation=propose takes name, allowlisted /proc or /sys path, parser '
                 '(single_float, key_value with literal pattern, or line_field with zero-based field_index), '
                 'optional scale and reason. Held-out evaluation with 19 placebos.'],
 'organ_trial': ['Declarative read-only Linux telemetry sensor trial (zero code execution). '
                 'name: snake_case; path: allowlisted /proc/pressure/*|/proc/stat|/proc/vmstat|/proc/meminfo|'
                 '/proc/loadavg|/proc/diskstats|/sys/class/thermal/*|/sys/devices/system/cpu/*/cpufreq/*|'
                 '/sys/class/hwmon/*; extract: single_float|key_value|line_field; key: prefix; '
                 'mode: value|delta|rate; n_samples defaults 32 (32..48). Auto-kept iff held-out RMSE beats '
                 'incumbent, monotonic time-index, AND all 19 shuffled placebos (p<=0.05) within 5ms rent.'],
 'propose_hypothesis': ['Record an unadjudicated INFERRED detective hypothesis (never updates lived predictors). '
                        'target_action: engine action name; predicted_outcome_class: WITNESSED_CHANGE|'
                        'WITNESSED_NO_CHANGE|CHANNEL_SUCCESS|CHANNEL_FAILURE|ATTEMPT_SUCCESS|ATTEMPT_REFUSED|'
                        'ATTEMPT_ERROR; hypothesis_text: concise falsifiable explanation (max 500 chars); '
                        'evidence_roots: optional comma-separated execution_root_ids. Scored read-only on future transitions.'],
 'runtime_observe': ['operation/target are needed for a useful call. service_status target is a known '
                     'unit/service identifier (e.g. maez); native defaults empty fail. Returns filtered '
                     'active/substate/PID/restarts/exit/result by scope. No argv/env/journal/HTTP body. '
                     'Unavailable observation is not absence.',
                     'linux_system_sample accepts target '
                     'cpu|memory|cpu_pressure|memory_pressure|io_pressure, and optional reason only. '
                     'linux_information_flow accepts target current_turn|previous_sampled_turn and optional '
                     'reason only. Both additionally require the actual scoped owner planner and current '
                     'flow book; ambient cannot create either.'],
 'search_files': ['content_query: optional literal substring, up to 128 characters. Returns scoped '
                  'relative path:line: snippets. Omit for filenames. pattern: basename glob (default *), e.g. *.py; no slash or backslash in pattern. '
                  'directory defaults to all roots for content or first root for filenames. offset defaults 0; '
                  'limit defaults 20, clamped to 1..50. Absolute directory must be within the existing '
                  'aperture.',
                  'Enumeration stops at depth 5. Per root, filenames scan up to 256 entries and content '
                  'up to 4096 entries. Content reads at most 16 MiB total. Private/excluded content is not '
                  'assessed. Coverage reports observed_matches/returned/offset/enumeration_complete; page '
                  'retained matches by offset plus returned, never infer global absence.'],
 'self_dev.propose_tests': ['Optional module: source path within the read roots. Bounded local Python '
                            'test call scan only. No external consultation or execution. Unscanned tests unknown.'],
 'self_diagnostic': ['Read the utility summary. Pass component from that summary for evidence, '
                     'authority and proposals. No active probes or promotion.'],
 'self_inspect': ['operation status|read|search is interpreted by the existing scoped dispatcher, with host '
                  'roots/exclusions. Optional path/pattern/offset/limit, start_line/end_line and content_query follow that dispatcher, not '
                  'arbitrary file access. Requires current authenticated owner technical-turn scope; status '
                  'does not create a workspace lease.'],
 'consult_frontier': ['question (1-2000 chars), subject_kind (public_topic or code_self_dev), optional '
                      'context (up to 6000 chars), provider (codex default or claude). Public excerpts only. '
                      'No names, private data or secrets. External untrusted advice, no fallback. '
                      'Alternatively receipt_id and integer offset=next_offset alone read a cached page '
                      'with no new call or charge.'],
 'web_search': ['query: choose minimal public search terms. Omit private conversation, personal details '
                'and third-party identities. Explicit subject_kind=public_topic required for ambient search. max_results '
                'defaults 5. Returned snippets are external claims; provider/network/current admission can '
                'fail.'],
 'workspace_file': ['operation create|read|edit uses a flat enrolled .txt name. Existing committed lease and '
                    'current owner scope are mandatory. create uses name/content; read uses name; edit '
                    'additionally binds lease_id/revision/expected_sha to current version and content. '
                    'Native dispatcher is authoritative; no enrollment here.'],
 'write_any_file': ['path and content: required strings; content is the complete proposed replacement. '
                    'reason defaults empty. Existing path/covenant/S7 checks and backup apply. Card proposal '
                    'uses params.plain_english; a proposal does not mean the file was written.']}


WORKSHOP_PROCEDURES = ("workshop_skill", "workshop_apprentice", "memory_lens", "workshop_reactor", "worktree_lab")


class SkillViews:
    """Invalidate only observations affected by a skill action in this turn."""

    def __init__(self):
        self.listings = set()
        self.latest = set()
        self.blocked = {}

    def record(self, seen, key, params, *, ok):
        op = params.get("operation")
        # A prerequisite can make a previously refused request executable.
        # Keep successful runs deduplicated, including expensive replays.
        if ok:
            prerequisite = params.get("mode") if op == "advantage" else op
            if prerequisite in ("mine_vault", "harvest", "freeze_benchmark"):
                for prior in self.blocked.pop(prerequisite, ()):
                    seen.pop(prior, None)
        elif op == "verify" and "candidate_id" in params:
            self.blocked.setdefault("mine_vault", set()).add(key)
        elif op == "witness":
            self.blocked.setdefault("harvest", set()).add(key)
        elif op == "advantage" and params.get("mode") == "evaluate":
            self.blocked.setdefault("freeze_benchmark", set()).add(key)
        if op in ("list", "status", "counterexamples", "verify_witness"):
            self.listings.add(key)
        if op in ("verify", "invoke", "stress_test", "train", "solve",
                  "evaluate_l1", "evaluate_l2", "audit", "demote",
                  "mine_vault", "harvest", "witness", "advantage"):
            for prior in self.listings:
                seen.pop(prior, None)
            self.listings.clear()
        if op in ("invoke", "stress_test", "solve") and "version" not in params and isinstance(params.get("name"), str):
            self.latest.add((params["name"], key))
        if op in ("verify", "train") and ok:
            for name, prior in tuple(self.latest):
                if name == params.get("name"):
                    seen.pop(prior, None)
                    self.latest.remove((name, prior))


class SelectionRefused(ValueError):
    pass


FORGE_FIELDS = ("operation", "name", "path", "parser", "pattern", "field_index", "scale", "reason")
INSPECTION_METADATA = frozenset({"reason", "reasoning"})
PRIVATE_INSPECTIONS = ("organ_forge", *WORKSHOP_PROCEDURES, "self_diagnostic", "self_dev.propose_tests")
INSPECTIONS = (*PRIVATE_INSPECTIONS, "read_file", "search_files", "self_inspect")


def private_inspection(action, completed):
    """Keep rejected local arguments out of observation and replay channels."""
    return action == "consult_frontier" or action in (PRIVATE_INSPECTIONS if completed else INSPECTIONS)


def call_params(call, *, selector="action"):
    """Preserve one argument map. Never turn a malformed inspection into defaults."""
    key = "params" if "params" in call else "arguments"
    params = call.get(key)
    if str(call.get(selector)).strip() == "consult_frontier":
        if call.keys() - {selector, key} - INSPECTION_METADATA:
            return None
        return params if key in call else {}
    if str(call.get(selector)).strip() not in INSPECTIONS:
        return {} if params is None else params
    if key not in call:
        return {k: v for k, v in call.items() if k != selector}
    if call.keys() - {selector, key} - INSPECTION_METADATA:
        return None  # mixed argument locations
    return params


def inspection_error(accepted, params):
    """Report names only. The same check covers direct calls and engine dispatch."""
    if not accepted:
        return None
    unknown = set(params).difference(INSPECTION_METADATA, accepted)
    if unknown:
        names = ", ".join(sorted(k if isinstance(k, str) and k.isidentifier() else ascii(k) for k in unknown))
        return ValueError(f"Unknown parameters: {names}. Accepted parameters: {', '.join(accepted)}")


def inspection(*first):
    """Keep positional compatibility while showing the primary keywords first."""
    def decorate(method):
        keys = tuple(inspect.signature(method).parameters)[1:]
        accepted = tuple(sorted(keys, key=lambda k: k not in first))

        @wraps(method)
        def checked(self, /, *args, **params):
            if error := inspection_error(accepted, params):
                raise error
            return method(self, *args, **{k: v for k, v in params.items() if k not in INSPECTION_METADATA})

        checked.inspection_keys = accepted
        return checked
    return decorate


def inspection_keys(engine, action):
    if action not in INSPECTIONS:
        return ()
    if action == "self_inspect":
        return engine._capability_registry().get("scoped", {}).get(action, {}).get("params", ())
    resolve = getattr(engine, "_resolve_action_handler", None)
    keys = getattr(resolve(action), "inspection_keys", ()) if resolve else ()
    return keys if isinstance(keys, tuple) else ()


def expose(*, owner='direct', ambient=False, family='operation', alias_of='', prerequisites=(), alternative='', unavailable_reason=''):
    """Local handler routing declaration, not a grant. Unknown tier0 stays closed."""
    if owner not in ('direct','approval_pipeline','unavailable') or type(ambient) is not bool:
        raise ValueError('invalid route annotation')
    def decorate(fn):
        fn.__capability_contract__ = dict(owner=owner,ambient=ambient,family=family,
                                         alias_of=alias_of,prerequisites=tuple(prerequisites),
                                         alternative=alternative,unavailable_reason=unavailable_reason)
        return fn
    return decorate


def _interface(method):
    if not callable(method):return []
    try:
        signature=inspect.signature(method)
    except (TypeError,ValueError):return []
    # Never repr evaluated defaults, arbitrary objects or runtime settings.
    return [dict(name=p.name,kind=p.kind.name,required=p.default is inspect.Parameter.empty
                 and p.kind not in (p.VAR_POSITIONAL,p.VAR_KEYWORD))
            for p in signature.parameters.values() if p.name not in ('self','cls')]


def registry(engine):
    spec=engine._capability_registry()
    tiers=dict(spec.get('tiers',{}));special=dict(spec.get('special',{}));scoped=dict(spec.get('scoped',{}))
    forbidden=set(spec.get('forbidden',()))
    # Find declared handlers not yet tier-registered too: discoverable, not a
    # silent default grant or a second hardcoded allowlist.
    handlers=set()
    for cls in type(engine).__mro__:
        handlers.update(n[4:] for n,v in vars(cls).items() if n.startswith('_do_') and callable(v))
    reverse={v[4:]:k for k,v in special.items()}
    names=set(tiers)|set(special)|set(scoped)|{reverse.get(n,n) for n in handlers}|forbidden
    rows={}
    for name in sorted(names):
        if type(name) is not str or NAME.fullmatch(name) is None:continue
        method=engine._resolve_action_handler(name)
        annotation=dict(getattr(method,'__capability_contract__',{})) if callable(method) else {}
        bound=callable(method) or name in scoped
        tier=tiers.get(name,2 if name in special else None)
        if name in forbidden:owner='unavailable';reason='permanent_engine_refusal'
        elif not bound:owner='unavailable';reason='no_bound_dispatch_handler'
        elif name in scoped:
            scope_info=scoped[name]
            reason=scope_info['scope'] if type(scope_info) is dict else scope_info
            owner='scoped' if reason in ('inspection_scope','workspace_lease') else 'unavailable'
        elif name=='technical_history':owner='unavailable';reason='separate_existing_typed_ambient_snapshot_route_requires_current_manifest_grant_not_generic_invocation'
        elif name=='frontier_investigate':owner='unavailable';reason='separate_existing_owner_frontier_offer_and_atomic_source_grant_not_generic_invocation'
        elif tier is None:owner='unavailable';reason='handler_not_registered_no_authority'
        elif annotation.get('owner'):owner=annotation['owner'];reason=annotation.get('unavailable_reason') or 'handler_route_declaration'
        elif tier in (2,3):owner='unavailable';reason='handler_needs_reviewed_route_contract; tier_registration_is_not_execution_authority'
        else:owner='unavailable';reason='no_verified_caller_for_unreviewed_tier0_or_unregistered_handler'
        rows[name]={'name':name,'kind':'action','tier':tier,'handler_bound':bound,
                    'registered':name in tiers or name in special or name in scoped,
                    'owner_route':owner,'ambient_route':'direct' if annotation.get('ambient') is True and owner!='unavailable' and tier is not None else 'unavailable',
                    'route_reason':reason,'family':annotation.get('family','operation'),
                    'alias_of':annotation.get('alias_of',''),'primitive_alternative':annotation.get('alternative',''),'interface':(_interface(method) if callable(method) else
                        [dict(name=p,kind='SCOPED_CONTRACT',required=False) for p in scoped.get(name,{}).get('params',())] if type(scoped.get(name)) is dict else []),
                    'contract':(inspect.getdoc(method) or '')[:160] if callable(method) else 'Existing scoped dispatcher owns validation and authority',
                    'prerequisites':list(annotation.get('prerequisites',())),
                    'authorization':'not_evaluated','operational_availability':'unknown_until_attempt'}
        if name == 'organ_forge':
            rows[name]['interface'] = [
                dict(name=p, kind='KEYWORD_ONLY', required=p == 'operation') for p in FORGE_FIELDS
            ]
        if name == 'consult_frontier':
            # The Python handler accepts missing and extra fields only to
            # return a typed refusal. Advertise the actual wire contract.
            rows[name]['interface'] = [
                dict(name=p, kind='KEYWORD_ONLY', required=False)
                for p in ('question', 'subject_kind', 'provider', 'context', 'receipt_id', 'offset')
            ]
    for name,info in OTHER_INTERFACES.items():
        rows[name]={'name':name,'kind':info['kind'],'contract':info['contract'],
                    'handler_bound':False,'registered':False,'owner_route':'unavailable',
                    'ambient_route':'unavailable','route_reason':'separate_interface_not_TOOL_CALL',
                    'interface':[],'authorization':'not_evaluated','operational_availability':'unknown_until_attempt'}
    return rows


_WRITE_ALIAS_REASON = (
    'Legacy file alias unavailable by design to preserve write safeguards. '
    'No notebook outcome implied.'
)


def _unavailable_write_alias(entry):
    # Presentation only. The internal family describes an adapter, never a repeated request.
    return (entry.get('name') == 'write_file'
            and entry.get('owner_route') == entry.get('ambient_route') == 'unavailable'
            and entry.get('family') == 'duplicate-execution-adapter'
            and entry.get('primitive_alternative') == 'write_any_file'
            and entry.get('route_reason') == 'duplicate_adapter_skips_primitive_specific_protection; separate_request_required')


def route(engine,name,*,mode='owner',technical_scope=False,frontier_offered=False):
    entry=registry(engine).get(name)
    if entry is None:return dict(selectable=False,route='unavailable',reason='unknown_capability')
    if name=='frontier_investigate':
        return dict(selectable=mode=='owner' and frontier_offered is True,
                    route='special_frontier' if mode=='owner' and frontier_offered is True else 'unavailable',
                    reason='existing_exact_frontier_offer_and_grant_required')
    selected=entry['ambient_route'] if mode=='ambient' else entry['owner_route'] if mode=='owner' else 'unavailable'
    if selected=='scoped':
        selected='direct' if technical_scope is True else 'unavailable'
    return dict(selectable=selected in ('direct','approval_pipeline'),route=selected,
                reason=_WRITE_ALIAS_REASON if _unavailable_write_alias(entry) else entry['route_reason'])


def selectable_names(engine,*,mode='owner',technical_scope=False,frontier_offered=False):
    return {name for name in registry(engine) if route(engine,name,mode=mode,technical_scope=technical_scope,
                                                     frontier_offered=frontier_offered)['selectable']}


def describe(engine,*,operation='list',name='',offset=0):
    if type(offset) is not int or isinstance(offset,bool) or not 0<=offset<=4096 or operation not in ('list','detail','contract'):
        raise ValueError('closed discovery operation/offset; no invocation')
    rows=registry(engine)
    result={'schema':SCHEMA,'standing':'construction_contract_not_identity_or_authority',
            'no_provider_or_authority_probe':True,'operation':operation}
    if operation=='contract':
        if type(name) is not str or NAME.fullmatch(name) is None:raise ValueError('bounded capability name required')
        entry=rows.get(name)
        if entry is None:
            result.update(name=name,status='unknown_capability',facts=[],next_offset=None)
        else:
            facts=list(PARAMETER_FACTS.get(name,()))
            if _unavailable_write_alias(entry):
                facts=[_WRITE_ALIAS_REASON + ' The separate write_any_file primitive retains '
                       'validation, audit/card, S7 and backup checks. No automatic translation or '
                       'queue fallback. Declared alias parameters for reference only: '
                       + json.dumps(entry['interface'],sort_keys=True,separators=(',',':'))]
            elif entry['kind']=='EXPERIENCE_directive':
                # A directive has no tool handler, action params or approval card.
                facts=[NOTEBOOK_PROTOCOL+' op='+name.split('.',1)[1]+' '+entry['contract']]
            else:
                if entry.get('primitive_alternative'):
                    facts.insert(0,'This duplicate adapter is discoverable but NOT generic-dispatchable: it can skip protection applied to its primitive. A separate Maez-selected '+entry['primitive_alternative']+' request may propose the intended operation through that primitive full validation/audit/card/S7/snapshot path. No automatic translation or queue wrapper.')
                facts+=list(COMMON_CONTRACT_FACTS)
                method=engine._resolve_action_handler(name)
                # Complete doc text is paged as source claims, not truncated silently.
                doc=inspect.getdoc(method) or entry.get('contract','')
                facts.extend('Native docstring excerpt: '+doc[i:i+512] for i in range(0,len(doc),512))
                facts.append('Exact native interface: '+json.dumps(entry['interface'],sort_keys=True,separators=(',',':')))
            # One fact per page keeps full vocabularies inside the 1400 cap.
            # Large signatures are divided into complete character-labelled chunks.
            pieces=[fact[i:i+900] for fact in facts for i in range(0,len(fact),900)]
            selected=pieces[offset:offset+1]
            result.update(name=name,total_parts=len(pieces),offset=offset,parts=selected,
                          next_offset=offset+len(selected) if offset+len(selected)<len(pieces) else None,
                          part_semantics='ordered source fact text; continued parts concatenate within the fact')
    elif operation=='list':
        names=sorted(rows);selected=names[offset:offset+PAGE]
        result.update(total=len(names),offset=offset,next_offset=offset+len(selected) if offset+len(selected)<len(names) else None,
                      entries=[{k:rows[n].get(k) for k in ('name','kind','handler_bound','owner_route','ambient_route')} for n in selected])
    else:
        if type(name) is not str or NAME.fullmatch(name) is None:raise ValueError('bounded capability name required')
        entry=dict(rows.get(name,{'name':name,'handler_bound':False,'interface':[],'route_reason':'unknown_capability'}))
        if _unavailable_write_alias(entry):
            entry.update(family='legacy-file-alias',route_reason=_WRITE_ALIAS_REASON)
        entry.pop('contract',None)  # full text is available through operation:contract
        entry['contract_lookup']={'operation':'contract','name':name,'offset':0}
        if name == "workshop_skill":
            # The full parameter vocabulary is paged through contract_lookup.
            entry["prerequisites"] = ["Optional offline skill operations. See contract for parameters."]
        elif name == "workshop_apprentice":
            entry["prerequisites"] = ["Optional offline skill composition. See contract for parameters."]
        elif name in ("workshop_reactor", "worktree_lab"):
            entry["prerequisites"] = ["Optional offline experiments. See contract for parameters."]
        elif name == "memory_lens":
            entry["prerequisites"] = ["Optional shadow-only memory experiments. See contract for parameters."]
        parameters=entry['interface'];entry['interface']=parameters[offset:offset+PAGE]
        entry['interface_total']=len(parameters);entry['interface_offset']=offset
        entry['next_interface_offset']=offset+len(entry['interface']) if offset+len(entry['interface'])<len(parameters) else None
        result['entry']=entry
    text=json.dumps(result,sort_keys=True,separators=(',',':'))
    if len(text)>1400:
        # Never return invalid silently truncated JSON. This rare large contract
        # remains pageable and its source is described as not delivered.
        return json.dumps({'schema':SCHEMA,'operation':operation,'status':'contract_page_exceeds_bound',
                           'name':name,'offset':offset,'not_delivered':True},sort_keys=True)
    return text


def bootstrap(engine,*,mode='owner'):
    rows=registry(engine)
    def hint(name, row):
        if mode == "owner" and row["owner_route"] == "direct" and (name in INSPECTIONS or name == "consult_frontier"):
            return " (" + " ".join(row["prerequisites"]) + ")"
        return ""

    names='; '.join(n+'='+('EXPERIENCE' if r['kind']=='EXPERIENCE_directive'
                         else 'unavailable_alias' if _unavailable_write_alias(r)
                         else 'owner_proposal' if r['owner_route']=='approval_pipeline' and mode=='owner'
                         else ('selectable' if route(engine,n,mode=mode)['selectable'] else 'conditional_or_separate'))
                    +hint(n,r)
                    for n,r in rows.items())
    from core.search.query import SEARCH_CONTRACT

    search = SEARCH_CONTRACT + "\n" if "web_search" in rows else ""
    if "fetch_url" in rows:
        search += "fetch_url: " + PARAMETER_FACTS["fetch_url"][0] + "\n"
    return GUIDE+'\n'+search+NOTEBOOK_PROTOCOL+'\nConstruction catalogue (not identity; these are names, not independent abilities): '+names


def dispatch_selected(engine,action,params,*,mode='owner',technical_scope=False,frontier_offered=False,
                      pipeline=None,reasoning='',action_id='',request_context=None,read_choice=None):
    if action in (None,'DONE','QUIET','REFUSE','ASK'):return None
    if type(params) is not dict:raise SelectionRefused('params_must_be_object')
    if mode == "ambient" and action in ("web_search", "fetch_url"):
        from core.search.query import ambient_web_refusal
        refusal = ambient_web_refusal(action, params)
        if refusal:
            from core.self_dev.diagnostic_report import note_selection
            note_selection(engine, action, refused=True)
            raise SelectionRefused(f"authority_refused {refusal}: {action} requires an explicit public topic")
    decision=route(engine,action,mode=mode,technical_scope=technical_scope,frontier_offered=frontier_offered)
    if not decision['selectable']:
        from core.self_dev.diagnostic_report import note_selection
        note_selection(engine, action)
        raise SelectionRefused(decision['reason'])
    if decision['route']=='approval_pipeline':
        if pipeline is None:
            from core.self_dev.diagnostic_report import note_selection
            note_selection(engine, action)
            raise SelectionRefused('approval_pipeline_unavailable; nothing executed')
        return pipeline.handle_action(action=action,params=dict(params),reason=reasoning,
                                      **dict(request_context or {}))
    if decision['route']!='direct':raise SelectionRefused('existing_specialized_source_route_required')
    tier=engine._capability_registry()['tiers'].get(action)
    if type(tier) is not int:raise SelectionRefused('unregistered_tier; nothing executed')
    # Exact name/material preserved; NEVER call public delayed queue wrappers.
    # Host-only decision provenance is separate from primitive arguments.
    evidence = {'read_choice': read_choice} if action == 'workshop_read' and read_choice is not None else {}
    return engine._execute_action(action,dict(params),reasoning,tier=tier,action_id=action_id,**evidence)
