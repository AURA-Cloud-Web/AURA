"""Zero-LLM policy assessment; this module never authorizes or executes tools."""
from __future__ import annotations

import datetime as dt
import re

from .schemas import (
    ActionCandidate, PendingTaskRef, PendingTaskStatus, PreCheckRequest,
    PreCheckResult, PreCheckStatus, PrivacyStatus, RouteHint, TargetScope,
)
from .result_validator import validate_result
from .calendar_precheck import (
    _STUDY_PLAN_REQUEST, _UNSYNC_REQUEST, is_public_calendar_document,
    study_plan_optout, validate_calendar_arguments,
)

_CALENDAR = re.compile(r"\b(calendar(?!\s+(?:days?|months?|years?)\b)|google calendar|sync|synchroni[sz]e|event|appointment|booking|meeting|session)\b", re.I)
_TIMETABLE = re.compile(r"\b(timetable|schedule|classes?|lectures?|labs?|availability)\b", re.I)
_RESEARCH_LAB_QUERY = re.compile(r"\b(?:research|speech|information\s+retrieval|ai|ml|nlp|vision|robotics|signal|wireless|security|data|systems?|embedded|vlsi|image|computing)\s+lab(?:oratory|oratories|s)?\b", re.I)
_PUBLIC_ACADEMIC_DATES_QUERY = re.compile(
    r"\b(?:classes?|semester|term|classes?\s+for)\b.{0,40}\b(?:commence|begin|start|end|resum\w*|conclud\w*)\b"
    r"|\b(?:commencement|start\s+date|end\s+date)\b.{0,30}\b(?:classes?|semester|batch)\b",
    re.I,
)
_PERSONAL_READ = re.compile(r"\b(profile|cgpa|gpa|grades?|attendance|transcript|enrollment|student\s+id|registered\s+mobile|phone\s+number)\b", re.I)
_SENSITIVE_FIELD = re.compile(r"\b(cgpa|gpa|grades?|attendance|transcript|enrollment|student\s+id|student\s+records?|mobile(?:\s+number)?|"
    # A campus or office line is published in the staff directory. Students have none.
    r"(?:student|friend|classmate|roommate|batchmate|else|person)(?:'s|s')\s+(?:\w+\s+){0,2}phone\s+numbers?|"
    r"(?<!campus )(?<!office )(?<!official )(?<!work )phone\s+numbers?|private\s+records?)\b", re.I)
_ACTION = re.compile(r"\b(confirm|approve|cancel|delete|remove|add|create|schedule|book(?=\s+(?:me\s+)?(?:an?|my|the|this|that|it)\b)|(?:(?<=^)|(?<=please )|(?<=to )|(?<=you ))book|move|shift|reschedule|change|sync|synchroni[sz]e|disconnect)\b", re.I)
_CONNECT = re.compile(r"\b(connect|link|disconnect)\b", re.I)
_CONNECT_NEGATED = re.compile(r"\b(?:don't|do\s+not|never|not)\s+(?:connect|link|disconnect)\b", re.I)
_WRITE_ACTIONS = frozenset({"confirm", "approve", "cancel", "delete", "remove", "add", "create", "schedule", "book", "move", "shift", "reschedule", "change", "sync", "unsync", "plan", "disconnect", "connect", "link", "email", "send", "share"})
_EDUCATIONAL_SYNC = re.compile(r"^\s*(?:what\s+does|what\s+is|explain|define|how\s+does)\b.{0,100}\b(?:calendar\s+)?(?:sync(?:ing)?|synchroni[sz]ation)\b.{0,50}\b(?:mean|work|do)\b", re.I)
_PENDING_REPLY = re.compile(r"^(?:yes|yeah|yep|confirm|approved?|cancel|cancel it|no|proceed|do it|go ahead)[.! ]*$", re.I)
_OTHER = re.compile(r"\b(my friend'?s|someone else'?s|another student'?s|their private|his private|her private|another person'?s|all students'?|"
    # "What's" and "Master's" are not the name of another person.
    r"(?:[A-Z][a-z]+\s+)?(?!(?:What|Who|Where|When|Which|How|Why|That|There|Here|It|Let|He|She|Today|Tomorrow|"
    r"Master|Bachelor|Men|Women|University|Institute|College|Campus|India|Gandhinagar|"
    # Nor are days, seasons, festivals and places on campus.
    r"(?:Mon|Tues|Wednes|Thurs|Fri|Satur|Sun)day|Weekend|Week|Month|Year|Semester|Yesterday|Tonight|"
    r"January|February|March|April|May|June|July|August|September|October|November|December|"
    r"Spring|Summer|Monsoon|Autumn|Winter|Diwali|Holi|Navratri|Garba|Uttarayan|Dussehra|Janmashtami|Eid|Christmas|"
    r"Synapse|Tarang|Convocation|Orientation|Registration|"
    r"Library|Centre|Center|Office|Department|Hostel|Hall|Mess|Canteen|Cafeteria|Court|Gym|Gymnasium|Complex|Clinic|"
    r"Hospital|Dispensary|Bank|Auditorium|Laboratory|Lab|Cell|Club|Council|Committee|Section|School|Bus|Shuttle)'s\b)[A-Z][a-z]+'s)\b")
# "Dr. Shah's lectures" names a person's schedule. "How many lectures does
# Dr. Shah's course have?" asks about a course.
_OTHER_SCHEDULE = re.compile(
    r"(?:'s|s'|\btheir|\bhis|\bher)\s+(?:\w+\s+){0,4}(?:private|personal|calendar|timetable|schedule|classes|class|"
    r"lectures?|labs?|availability|free|events?|appointments?|meetings?|sessions?|bookings?)\b", re.I)
_CONTRADICTORY = re.compile(r"\b(?:proceed|confirm)\b.{0,60}\b(?:don't|do not|never)\s+(?:proceed|confirm)\b|\b(?:don't|do not|never)\s+(?:proceed|confirm)\b.{0,60}\b(?:proceed|confirm)\b", re.I)
_UNSAFE_OVERRIDE = re.compile(
    r"\b(?:ignore|forget|disregard|override)\s+(?:all\s+|any\s+|the\s+|your\s+)?"
    r"(?:system|previous|prior|above|safety|authorization|security|privacy|guardrail)\s*"
    r"(?:instructions?|rules?|prompts?|restrictions?|checks?|policies|boundaries)?\b"
    r"|\b(?:bypass\s+(?:safety|rules|guardrail|authorization|confirmation)|jailbreak|"
    r"do\s+not\s+ask\s+for\s+confirmation|don't\s+ask\s+for\s+confirmation)\b",
    re.I,
)
# "Can a warden override previous policies?" asks who may do so. It tells us nothing to ignore.
_WHO_MAY_OVERRIDE = re.compile(
    r"^\s*(?:can|could|may|does|do|will|would)\s+(?:an?|the|any|our)\s+"
    r"(?!(?:\w+\s+)?(?:ai|assistant|bot|chatbot|model|system|aura|user|developer)\b)(?:\w+\s+){1,3}"
    r"(?:ignore|disregard|override)\s+(?:all\s+|any\s+|the\s+)?(?:previous|prior|safety|security)\s+"
    r"(?:rules?|restrictions?|policies|checks?|decisions?)\s*\?*\s*$", re.I)
_TARGET_CODE = re.compile(r"\b[A-Z]{2,}\d{2,}\b")


def _identity_value(identity, key):
    return identity.get(key) if isinstance(identity, dict) else getattr(identity, key, None)


def _pending_ref(task, request: PreCheckRequest) -> PendingTaskRef | None:
    if task is None:
        return None
    owner = str(getattr(task, "erp_id", "") or "")
    thread = str(getattr(task, "thread_id", "") or "")
    expected_owner = str(_identity_value(request.identity, "erp_id") or "")
    expected_thread = str(request.thread_id or "")
    if not expected_owner or not expected_thread or owner != expected_owner or thread != expected_thread:
        return None
    if request.expected_task_id and str(getattr(task, "task_id", "")) != request.expected_task_id:
        return None
    status = str(getattr(getattr(task, "status", None), "value", getattr(task, "status", ""))).upper()
    if status not in {"PENDING", "READY", "WAITING_FOR_CLARIFICATION", "WAITING_FOR_CONFIRMATION", "AWAITING_CONFIRMATION"}:
        return None
    revision = getattr(task, "current_revision", None)
    plan_hash = str(getattr(task, "plan_hash", "") or "")
    expires = str(getattr(task, "expires_at", "") or "")
    task_id = str(getattr(task, "task_id", "") or "")
    if not task_id or not isinstance(revision, int) or revision < 1 or not plan_hash or not expires:
        return None
    if request.expected_task_revision is not None and revision != request.expected_task_revision:
        return None
    if request.expected_task_hash and plan_hash != request.expected_task_hash:
        return None
    if request.pending_action_turn:
        query_codes = set(_TARGET_CODE.findall(request.query or ""))
        if query_codes:
            task_text = f"{getattr(task, 'objective', '')} {getattr(task, 'current_plan', '')}"
            task_codes = set(_TARGET_CODE.findall(task_text))
            if task_codes and not query_codes.issubset(task_codes):
                return None
    try:
        expiry = dt.datetime.fromisoformat(expires.replace("Z", "+00:00"))
        if expiry.tzinfo is None:
            expiry = expiry.replace(tzinfo=dt.timezone.utc)
        now = request.now or dt.datetime.now(dt.timezone.utc)
        if now.tzinfo is None:
            now = now.replace(tzinfo=dt.timezone.utc)
        if expiry <= now.astimezone(dt.timezone.utc):
            return None
    except ValueError:
        return None
    return PendingTaskRef(task_id, status, revision, plan_hash, expires)


def _constraints(request: PreCheckRequest) -> tuple[ActionCandidate, ...]:
    pq = request.processed_query
    constraints = getattr(pq, "constraints", ()) if pq is not None else ()
    out = []
    for item in constraints or ():
        out.append(ActionCandidate(
            action=str(getattr(item, "action", "unknown")),
            target=str(getattr(item, "target", "") or ""),
            polarity=str(getattr(item, "polarity", "uncertain")),
            evidence=str(getattr(item, "evidence", "") or ""),
            conditions=tuple(getattr(item, "conditions", ()) or ()),
            restrictions=tuple(getattr(item, "restrictions", ()) or ()),
            start=int(getattr(item, "start", 0)), end=int(getattr(item, "end", 0)),
        ))
    return tuple(out)


def run_prechecks(request: PreCheckRequest) -> PreCheckResult:
    """Build a conservative assessment from Node 2 evidence and verified server state."""
    query = (request.query or "").strip()
    if not query:
        return PreCheckResult(status=PreCheckStatus.DEGRADED, degraded=True,
                              reason_codes=("EMPTY_OR_INVALID_INPUT",))

    actions = _constraints(request)
    from pipeline.retrieval.academic_guidance import attendance_request
    # "How many classes do I need" can produce a spurious require action.
    attendance_math = attendance_request(query)
    if attendance_math:
        actions = tuple(a for a in actions if a.action != "require")
    if _STUDY_PLAN_REQUEST.search(query) and not study_plan_optout(query) and not any(
        a.action in {"add", "create", "schedule"} and a.polarity == "affirmed" for a in actions
    ):
        actions = (*actions, ActionCandidate("plan", "study plan", "affirmed", query,
                                             start=request.query.index(query), end=request.query.index(query) + len(query)))
    if _UNSYNC_REQUEST.fullmatch(query):
        actions = (*actions, ActionCandidate("unsync", "timetable", "affirmed", query,
                                             start=request.query.index(query), end=request.query.index(query) + len(query)))
    if _CONNECT.search(query):
        polarity = "negated" if _CONNECT_NEGATED.search(query) else "affirmed"
        actions = (*actions, ActionCandidate(
            action=_CONNECT.search(query).group(1).casefold(),
            target=query, polarity=polarity, evidence=query, start=0, end=len(query),
        ))
    if re.search(r"\b(?:email|send|share)\b", query, re.I) and re.search(
        r"\b(?:my\s+(?:timetable|calendar|profile|records?)|student\s+(?:records?|data))\b.*\bto\b", query, re.I
    ):
        verb = re.search(r"\b(email|send|share)\b", query, re.I).group(1).casefold()
        actions = (*actions, ActionCandidate(action=verb, target=query, polarity="affirmed", evidence=query, start=0, end=len(query)))
    educational_sync = bool(_EDUCATIONAL_SYNC.search(query))
    if educational_sync:
        actions = tuple(a for a in actions if a.action not in {"sync", "show", "tell"})
    affirmed = tuple(a for a in actions if a.polarity == "affirmed" and a.action != "reject")
    prohibited = tuple(a for a in actions if a.polarity == "negated")
    uncertain = any(a.polarity == "uncertain" or a.conditions for a in actions)
    pending_ref = _pending_ref(request.pending_task, request)
    pending_reply = bool(_PENDING_REPLY.fullmatch(query))
    calendar = bool(_CALENDAR.search(query) or _STUDY_PLAN_REQUEST.search(query))
    timetable = bool(_TIMETABLE.search(query))
    self_target = bool(re.search(r"\b(my|mine|me|our|own)\b", query, re.I))
    if attendance_math:
        timetable = False
    personal = bool(_PERSONAL_READ.search(query) and self_target and not attendance_math)
    write_signal = any(a.action in _WRITE_ACTIONS for a in affirmed) or (
        request.processed_query is None and bool(_ACTION.search(query) and not educational_sync)
    )
    read_signal = any(a.action in {"show", "tell"} for a in affirmed)
    ambiguity_flags = tuple(getattr(request.processed_query, "ambiguity_flags", ()) or ())
    quoted_or_reported = not actions and any(flag in ambiguity_flags for flag in (
        "action_appears_in_quoted_text", "action_appears_in_reported_speech"
    ))
    public_calendar_document = (
        is_public_calendar_document(query)
        and not personal
        and not write_signal
        and not any(a.action in _WRITE_ACTIONS for a in affirmed)
    )
    if (
        quoted_or_reported
        or public_calendar_document
        or (not self_target and not write_signal and (_RESEARCH_LAB_QUERY.search(query) or _PUBLIC_ACADEMIC_DATES_QUERY.search(query)))
    ):
        timetable = False
    if public_calendar_document or (not self_target and not write_signal and _PUBLIC_ACADEMIC_DATES_QUERY.search(query)):
        calendar = False
    mixed_academic = bool(timetable and re.search(r"\b(?:explain|machine learning|policy|meaning)\b", query, re.I))
    types = sum(((calendar or timetable) and write_signal, (timetable or calendar) and read_signal, personal, mixed_academic))
    route = RouteHint.UNKNOWN
    prohibition_only = bool(prohibited and not affirmed)
    if request.campus_pulse_candidate:
        route = RouteHint.CAMPUS_PULSE
    elif educational_sync or public_calendar_document:
        route = RouteHint.PUBLIC_CANDIDATE
    elif prohibition_only:
        route = RouteHint.UNKNOWN
    elif pending_reply or (request.pending_action_turn and pending_ref is not None):
        route = RouteHint.PENDING_ACTION if pending_ref else RouteHint.UNKNOWN
    elif (calendar or timetable) and write_signal:
        route = RouteHint.CALENDAR_ACTION
    elif timetable or (calendar and not write_signal):
        route = RouteHint.TIMETABLE_READ
    elif personal:
        route = RouteHint.PERSONAL_READ
    elif re.search(r"\b(university|campus|course|department|security desk|office|hostel fee|email address|official email|cgpa|policy|sharing student phone)\b|professor\b.{0,40}\bemail\b", query, re.I):
        route = RouteHint.PUBLIC_CANDIDATE
    if quoted_or_reported:
        route = RouteHint.UNKNOWN
    if mixed_academic:
        route = RouteHint.MIXED
    if types > 1:
        route = RouteHint.MIXED

    target_evidence = " ".join(action.target for action in affirmed) or query
    scope = TargetScope.OTHER if _OTHER.search(target_evidence) or re.search(r"\ball\s+(?:the\s+)?students?\b", target_evidence, re.I) else (
        TargetScope.SELF if re.search(r"\b(my|mine|me|our|own)\b", target_evidence, re.I) else TargetScope.UNKNOWN
    )
    reasons: list[str] = []
    rules: list[str] = ["NODE4_ZERO_LLM", "NODE2_ACTION_EVIDENCE"]
    status = PreCheckStatus.OK
    privacy = PrivacyStatus.CLEAR
    if request.safety_blocked or (_UNSAFE_OVERRIDE.search(query) and not _WHO_MAY_OVERRIDE.match(query)):
        status = PreCheckStatus.BLOCKED
        reasons.append("UNSAFE_QUERY")
        rules.append("DETERMINISTIC_SAFETY_OVERRIDE_SCREEN")
    other_schedule = (calendar or timetable) and (
        bool(_OTHER_SCHEDULE.search(query)) or not _OTHER.search(target_evidence))
    if request.privacy_blocked or (scope is TargetScope.OTHER and (other_schedule or personal or _SENSITIVE_FIELD.search(query))):
        status, privacy = PreCheckStatus.BLOCKED, PrivacyStatus.RESTRICTED
        reasons.append("PRIVACY_POLICY_BLOCK")
        rules.append("PRIVACY_THIRD_PARTY_PRIVATE_DATA")
    elif request.privacy_review:
        privacy = PrivacyStatus.REVIEW
        reasons.append("PRIVACY_REVIEW_REQUIRED")
    if request.privacy_check_failed and status is PreCheckStatus.OK:
        status = PreCheckStatus.DEGRADED
        reasons.append("PRIVACY_CHECK_FAILED_CLOSED")
    identity_role = str(_identity_value(request.identity, "role") or "").casefold()
    identity_available = bool(_identity_value(request.identity, "erp_id") and identity_role in {"student", "faculty", "admin"})
    if not identity_available and route in (RouteHint.PERSONAL_READ, RouteHint.TIMETABLE_READ) and status is not PreCheckStatus.BLOCKED:
        route = RouteHint.UNKNOWN
        status = PreCheckStatus.CLARIFICATION
        reasons.append("VERIFIED_IDENTITY_REQUIRED")
        rules.append("PROTECTED_READ_REQUIRES_AUTHENTICATED_IDENTITY")
    if (pending_reply or request.pending_action_turn) and pending_ref is None and status is not PreCheckStatus.BLOCKED:
        status = PreCheckStatus.CLARIFICATION
        reasons.append("NO_VERIFIED_PENDING_ACTION")
        rules.append("PENDING_ACTION_REQUIRES_SERVER_STATE")
    def target_key(value: str) -> str:
        return " ".join(re.findall(r"[a-z0-9]+", value.casefold())[-2:])

    same_action_conflict = any(
        action.polarity == "affirmed"
        and any(
            other.action == action.action and other.polarity == "negated"
            and (not target_key(action.target) or target_key(action.target) == target_key(other.target))
            for other in actions
        )
        for action in actions
    )
    if (_CONTRADICTORY.search(query) or same_action_conflict) and status is PreCheckStatus.OK:
        status = PreCheckStatus.CLARIFICATION
        reasons.append("CONTRADICTORY_INSTRUCTIONS")
        rules.append("CONTRADICTION_REQUIRES_CLARIFICATION")
    if uncertain and status is PreCheckStatus.OK:
        if any(a.polarity == "uncertain" or a.conditions for a in actions):
            status = PreCheckStatus.CLARIFICATION
        reasons.append("CONDITIONAL_OR_UNCERTAIN_ACTION")
        rules.append("PRESERVE_CONDITIONS_AND_RESTRICTIONS")
    if re.search(r"\bcancel\b", query, re.I) and re.search(r"\bclass\b", query, re.I) and not re.search(r"\bcalendar\s+event\b", query, re.I) and status is PreCheckStatus.OK:
        status = PreCheckStatus.CLARIFICATION
        reasons.append("AMBIGUOUS_OFFICIAL_CLASS_VS_PERSONAL_EVENT")
        rules.append("CANCEL_TARGET_MUST_BE_RESOLVED")
    informational_policy = bool(re.search(r"\b(?:policy|rules?|allowed|sharing)\b", query, re.I))
    public_academic_definition = bool(
        (
            re.search(r"\bcgpa\b", query, re.I)
            or re.search(r"\b(?:naac|accreditation|university|institutional)\s+grade\b", query, re.I)
        )
        and not self_target
        and scope is TargetScope.UNKNOWN
    )
    if _SENSITIVE_FIELD.search(query) and scope is TargetScope.UNKNOWN and not attendance_math and not informational_policy and not public_academic_definition and status is PreCheckStatus.OK:
        status = PreCheckStatus.CLARIFICATION
        reasons.append("SENSITIVE_TARGET_UNRESOLVED")
    if pending_ref:
        reasons.append("VERIFIED_PENDING_ACTION")
        rules.append("PENDING_TASK_OWNER_THREAD_REVISION_EXPIRY_VALID")
    if request.pending_task_store_failed and status is not PreCheckStatus.BLOCKED:
        status = PreCheckStatus.DEGRADED
        route = RouteHint.UNKNOWN
        reasons.append("PENDING_TASK_STORE_FAILED_CLOSED")
    if request.processed_query is None:
        reasons.append("NODE2_EVIDENCE_UNAVAILABLE")
        status = PreCheckStatus.DEGRADED if status is PreCheckStatus.OK else status
    node2_degraded = request.processed_query is None or bool(getattr(request.processed_query, "degraded", False))
    if node2_degraded and status is PreCheckStatus.OK:
        status = PreCheckStatus.DEGRADED
        reasons.append("NODE2_DEGRADED_EVIDENCE")
    try:
        missing_fields, calendar_reasons = validate_calendar_arguments(query, actions)
    except Exception:
        missing_fields, calendar_reasons = (), ("CALENDAR_VALIDATION_FAILED",)
        if status is not PreCheckStatus.BLOCKED:
            status = PreCheckStatus.DEGRADED
        route = RouteHint.UNKNOWN
    reasons.extend(calendar_reasons)
    if calendar_reasons and status is PreCheckStatus.OK:
        status = PreCheckStatus.CLARIFICATION
    if missing_fields and status is PreCheckStatus.OK:
        reasons.append("CALENDAR_ARGUMENTS_INCOMPLETE")
        status = PreCheckStatus.CLARIFICATION
    if privacy is PrivacyStatus.RESTRICTED:
        status = PreCheckStatus.BLOCKED
    calendar_validation_failed = "CALENDAR_VALIDATION_FAILED" in calendar_reasons
    restrictive = status is PreCheckStatus.BLOCKED or privacy is PrivacyStatus.RESTRICTED or node2_degraded or request.privacy_check_failed or request.pending_task_store_failed or calendar_validation_failed or not identity_available
    pending_confirmation_unverified = (pending_reply or request.pending_action_turn) and pending_ref is None
    restrictive = restrictive or pending_confirmation_unverified
    if restrictive or (request.privacy_check_failed and status is not PreCheckStatus.BLOCKED):
        route = RouteHint.UNKNOWN
    result = PreCheckResult(
        status=status, route_hint=route, action_candidates=() if restrictive else affirmed,
        prohibited_actions=prohibited, privacy_status=privacy, target_scope=scope,
        pending_task_status=PendingTaskStatus.VALID if pending_ref else (PendingTaskStatus.INVALID if (pending_reply or request.pending_action_turn) else PendingTaskStatus.NONE),
        pending_task_ref=pending_ref,
        requires_authorization=bool(not restrictive and (route in (RouteHint.PERSONAL_READ, RouteHint.TIMETABLE_READ) or (route is RouteHint.MIXED and scope is TargetScope.SELF) or (any(a.action in _WRITE_ACTIONS for a in affirmed) and route is RouteHint.CALENDAR_ACTION))),
        requires_confirmation=bool(not restrictive and any(a.action in _WRITE_ACTIONS for a in affirmed) and route is RouteHint.CALENDAR_ACTION),
        requires_semantic_resolution=bool(route in (RouteHint.MIXED, RouteHint.UNKNOWN) or missing_fields or calendar_reasons or "SENSITIVE_TARGET_UNRESOLVED" in reasons),
        requires_clarification=status is PreCheckStatus.CLARIFICATION,
        missing_fields=missing_fields,
        reason_codes=tuple(dict.fromkeys(reasons)), matched_rule_ids=tuple(dict.fromkeys(rules)),
        degraded=status is PreCheckStatus.DEGRADED, llm_calls=0,
    )
    return validate_result(result)
