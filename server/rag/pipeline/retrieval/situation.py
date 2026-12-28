"""Translate an incident into document vocabulary without changing the user's question.

Only the lexical topic view uses these hints. When search has no usable evidence,
a service heading AND a matching action in the same passage can supply limited
context. Neither an isolated symptom nor a phone number is sufficient.
"""
from dataclasses import dataclass
import re

from .policy_situations import policy_terms


@dataclass(frozen=True)
class Situation:
    topic: str
    heading: str
    action: str
    detail: str
    policy: bool = False

    def search_text(self):
        return f"{self.topic} {self.action}"

    def supported(self, meta):
        # Institutional reports often quote help services or aggregate
        # their use. They are poor substitutes for service instructions.
        if re.search(r"\b(?:proforma|annual report|minutes of|accreditation)\b", meta.get("title") or "", re.I):
            return False
        title = " ".join(str(meta.get(k) or "") for k in ("title", "h1", "h2", "h3"))
        body = re.sub(r"^(?:H[1-4]|Document Title):[^\n]*", "", meta.get("text") or "", flags=re.M)
        return bool(re.search(self.heading, title, re.I) and re.search(self.detail, body, re.I))


# A situation may be described without naming the service. Use only combinations
# with a specific topic and a request for a procedure, office or other attribute.
_CONTACT = r"\b(?:contact|phone|number|call|email|reach|intercom|helpline|talk to|speak to|whom|who)\b"
_CHANNEL = r"\w@\w|\b(?:helpline|intercom|ext\.?|phone|mobile|email|contact)\b.{0,45}\d{3}|\b\d[\d ()-]{7,24}\d\b"
_MEDICAL = r"\b(?:medical|healthcare|nurs(?:e|ing)|ambulance)\b"
_HARASSMENT = r"sexual harassment|internal complaints? committee|\bICC\b"
_RAGGING = r"\b(?:anti[- ]?)?ragging\b"


def situation(query):
    q = query.lower()
    # Preserve safety and support routes when an incident mentions a room,
    # an employer or a disciplinary consequence in passing.
    if not re.search(r"\b(?:ragging|harass\w*|icc|posh|sexual\w*|bully\w*|emergency|ambulance|counsell?\w*|"
                     r"seniors?|threaten\w*|scholarships?|admissions?|medical|suicid\w*|self.harm|injur\w*|refund\w*)\b", q):
        terms = policy_terms(q)
        if terms:
            return Situation(*terms, policy=True)
    # An illness can explain an absence without being the object of the
    # question. Keep the student's actual academic or financial request.
    if re.search(r"\b(?:withdraw\w*|attendance|refund\w*|make[- ]?up exam|leave of absence|"
                 r"scholarships?|admission\w*|grades?|course code|credits?|placements?)\b", q):
        return None
    if re.search(r"\b(?:icc|posh|harass\w*|sexual(?:ly)? (?:comments?|advances?|assault)|unwanted touching|"
                 r"inappropriate touching|comments.{0,25}touching)\b", q) and not re.search(
            r"\b(?:cricket|tournament|world cup|touching upon)\b", q):
        topic, heading = "sexual harassment internal complaints committee ICC", _HARASSMENT
    elif re.search(_RAGGING, q) or (
        re.search(r"\bseniors?\b", q) and
        re.search(r"\b(?:forc\w*|troubl\w*|bully\w*|threaten\w*|made (?:me|us|juniors?))\b", q)
    ):
        topic, heading = "anti ragging", _RAGGING
    elif re.search(r"\b(?:counsell?ors?|mental health|feel(?:ing)? (?:very |really )?(?:low|down)|"
                   r"stressed|anxious|depressed|lonely)\b", q) and not re.search(
                       r"\b(?:admissions?|seat allotment|career|placement)\b", q):
        topic, heading = "stress management counselling", r"counsell?ing|stress management|wellness"
        if re.search(r"\b(?:anonymous|privately|private|confidential|anyone .*know|at night)\b", q):
            return Situation(topic, heading, "anonymous confidential online", r"confidential|anonymous")
    elif re.search(r"\b(?:medical|ambulance|sick|fever\w*|nurses?|doctor|injur\w*|asthma|medical emergency)\b", q):
        if re.search(r"\b(?:insurance|claim|mediclaim)\b", q):
            return None
        if re.search(r"\b(?:sick|injur\w*|asthma|ambulance|emergency|after hours)\b", q):
            return Situation("medical emergency", _MEDICAL, "ambulance emergency assistance",
                             r"ambulance|emergency (?:contact|transfer)|outside .*duty")
        if re.search(r"\b(?:doctor|nurses?)\b", q) and re.search(
                r"\b(?:when|hours?|timings?|time|morning|evening|night|today|tomorrow|before|after|available|free|"
                r"charge|cost|fees?|mon\w*|tue\w*|wed\w*|thu\w*|fri\w*|sat\w*|sun\w*|weekends?)\b", q):
            if re.search(r"\b(?:charge|cost|fees?|free (?:of charge|consultation)|consultation free)\b", q):
                return Situation("medical centre", _MEDICAL, "consultation charges", r"free|charges?|fees?")
            who = "nursing staff" if "nurse" in q else "visiting doctors"
            return Situation(who, r"nursing staff" if "nurse" in q else r"visiting doctors",
                             "schedule timings", r"\d[:.]\d\d|\d\s*(?:am|pm)\b")
        topic, heading = "medical centre", _MEDICAL
    elif re.search(r"\b(?:mediclaim|hospitali[sz]\w*|health insurance|cashless)\b", q):
        return Situation("medical insurance", r"insurance|mediclaim|claim", "hospitalisation claim procedure",
                         r"reimburs|claim|cashless")
    elif re.search(r"\b(?:hostel|warden)\b", q):
        if re.search(r"\b(?:repair\w*|maintenance|leak\w*|broken)\b", q):
            return Situation("hostel maintenance", r"hostel|maintenance", "complaint repairs",
                             r"maintenan|repair|complaint")
        if not re.search(r"\b(?:warden|supervisor|manager|committee)\b", q):
            return None
        topic, heading = "hostel", "hostel|emergency contact"
    else:
        return None

    if re.search(r"\b(?:what (?:could|can|will) they face|punish\w*|penalt\w*|guilty|consequences?|sanctions?)\b", q):
        return Situation(topic, heading, "penalties punishment", r"punish|penalt|expulsion|suspension|fine\b")
    if re.search(r"\b(?:complain\w*|report|file|inquiry)\b", q):
        if re.search(r"\b(?:scared|anonymous|confidential|find out)\b", q):
            return Situation(topic, heading, "confidentiality complaint", r"confidential|anonym")
        if re.search(r"\b(?:late|long|when|months?|deadline|days?)\b", q):
            return Situation(topic, heading, "complaint inquiry time limit", r"\b(?:days|months|weeks)\b")
        return Situation(topic, heading, "file complaint procedure", r"complain|submit|report")
    if heading == _HARASSMENT and re.search(r"\b(?:count as|cover\w*|definition|scope|qualif\w*)\b", q):
        return Situation(topic, heading, "definition scope", r"unwelcome|includes?|scope|appl(?:y|ies)")
    if re.search(_CONTACT, q):
        if re.search(r"\b(?:warden|supervisor|manager)\b", q):
            return Situation("hostel", "hostel|emergency contact", "warden supervisor contact",
                             r"(?:warden|supervisor|manager).{0,80}(?:" + _CHANNEL + ")")
        return Situation(topic, heading, "contact helpline email", _CHANNEL)
    return None


def evidence_allowed(query, meta):
    """An extra view must not silently drop dates, named people or programmes."""
    if re.search(r"\b(?:private (?:phone|number)|personal (?:mobile|phone|number)|home address)\b", query, re.I):
        return False
    if re.search(r"\b(?:prof(?:essor)?|dr|mr|mrs|ms|b\.?tech|m\.?tech|ph\.?d|mba|m\.?sc)\b", query, re.I):
        return False
    words = re.findall(r"\b(?:[A-Z]{2,}|\d{4}|[a-zA-Z]{2,5}\d{3,})\b", query)
    text = " ".join(str(meta.get(k) or "") for k in ("title", "h1", "h2", "h3", "text"))
    return all(w in {"DAU", "ICC", "POSH", "AM", "PM"} or re.search(rf"\b{w}\b", text, re.I) for w in words)


def search_hint(query):
    """Keep programme names and constraints in academic searches."""
    service = situation(query)
    if service:
        return f"{query} {service.search_text()}" if service.policy else service.search_text()
    if re.search(r"\b(?:job|positions?|faculty|professor|vacanc\w*|assistant|TA|internship|research assistant)\b",
                 query, re.I):
        return None
    # Exact marks, dates and thresholds are often the strongest search
    # terms. Extra general terms can push these out of the shortlist.
    if re.search(r"\d", query) and re.search(r"\b(?:apply|eligible|qualify|enrol|join)\b", query, re.I):
        return None
    additions = []
    for pattern, terms in (
        (r"can i (?:still )?(?:apply|enrol|join)|am i eligible|qualify for", "eligibility criteria"),
        (r"money back|withdraw (?:my )?admission|cancel (?:my )?(?:seat|admission)", "withdrawal fee refund"),
        (r"cannot afford|can['’]?t afford|financial (?:help|problem|difficulty)", "financial aid scholarship"),
        (r"(?:cpi|cgpa) (?:drops?|falls?|below|under)|academic warning", "academic probation"),
        (r"election campaign|asking for votes|canvass(?:ing)?", "election campaign rules"),
    ):
        if re.search(rf"\b(?:{pattern})\b", query, re.I):
            additions.append(terms)
    return " ".join([query, *additions]) if additions else None
