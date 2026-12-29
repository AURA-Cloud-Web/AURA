"""Match incident descriptions to policy vocabulary for the extra lexical search.

Each entry needs three signals: the domain in the question, the action in the
question and specific policy language in a passage from that domain. No rule
contains an answer, a document path or a penalty.
"""
import re

# (query domain, search terms, permitted headings, actions)
# Each action holds a question pattern, search terms and an evidence pattern.
_POLICIES = (
    (r"placements?|internships?|company (?:test|interview|hr|during|assessment)|registered for a company|recruitment|campus offer|piaac",
     "placements internship", r"placement|internship affairs|piaac", (
         (r"linkedin|social media|bad.?mouth|defam\w*|rant",
          "defamatory content social media", r"defam\w+|bad.mouthing|inappropriate content"),
         (r"rumou?rs?|(?:fake|misleading|false) (?:info\w*|message|post|news)",
          "spreading false misleading information", r"spreading (?:false|misleading)"),
         (r"parallel|simultaneous\w*|side by side|(?:internship|industry).{0,45}also.{0,25}(?:prof|industry)",
          "undisclosed parallel internships", r"parallel internships|internship alongside"),
         (r"(?:leave|quit|abandon|leaving|stop) (?:my |the |an? )?(?:summer )?internship",
          "leaving internship early approval", r"leaving an internship|abandon the program"),
         (r"fraud|embezzl\w*|financial misconduct",
          "financial misconduct fraud", r"financial misconduct|fraud at the company"),
         (r"cheat\w*|unfair (?:practice|means)|unauthori[sz]ed devices?",
          "unfair practices assessments", r"unfair practices|unauthori[sz]ed devices"),
         (r"skip|no.show|miss(?:ed|ing)? (?:the |my )?(?:test|interview|process)",
          "failure attend process registering", r"failure to attend|absence from mandatory|non.attendance"),
         (r"argu\w+|rude|misbehav\w+|insult\w*",
          "misconduct company officials", r"misconduct toward|misbehavio[u]?r"),
         (r"reject\w*|declin\w*|say no|back out",
          "reject offer ineligible", r"reject(?:ing|ion of) (?:a|an)|declining an|reject a maximum"),
         (r"complaint from|reported by (?:a |the )?company|before (?:my )?degree",
          "misconduct reported degree awarded", r"reported before degree|before degree confer"),
     )),
    (r"exams?|examinations?|mid[ -]?sems?|in[ -]?sems?|end[ -]?sems?|midterms?",
     "student leave policy", r"student leave|examination.*absence", (
         (r"miss(?:ed|ing)?|unable to (?:appear|attend)|retest|make.up (?:exam|test)",
          "missed exam application approval", r"missed exam|unable to appear|leave application approval"),
     )),
    (r"exams?|examinations?|mid[ -]?sems?|in[ -]?sems?|end[ -]?sems?|midterms?",
     "examination rules", r"examination rules", (
         (r"late|latecomers?|entry|arriv\w* after", "entry cutoff latecomers", r"entry cutoff|latecomers"),
         (r"mobile|phones?|identity card|id card|notes|unauthori[sz]ed material",
          "exam hall identity card material", r"identity card|mobile phones|unauthori[sz]ed material"),
         (r"borrow\w*|lend\w*|restroom|toilet|washroom|bathroom|leave my seat",
          "invigilator permission borrowing", r"invigilator.s permission|exchanging .borrowing"),
         (r"cheat\w*|copying|copied|unfair means",
          "copying unfair means", r"student copying|use of unfair means"),
     )),
    (r"library|resource cent(?:er|re)|library books?|short loan|reference books?",
     "library usage policy", r"library|resource cent(?:er|re)", (
         (r"overdue|late|fines?", "late fee overdue", r"overdue|late fee:"),
         (r"overnight|borrow\w*|take home|issue[ds]?", "borrowing rules loan reference",
          r"cannot borrow|not issued|inside rc only|borrowing privileges|reference materials"),
     )),
    (r"e-?mail|mail|whom|contact|call|reach", "student handbook points of contact",
     "points of contact", (
         (r"withdraw.{0,15}semester|semester withdrawal|academic leave", "semester withdrawal academic leave",
          r"nature of concern:.*semester withdrawal.*@"),
         (r"(?:drop|add|delete) (?:a |my |one )?course|course (?:drop|addition|deletion)",
          "course addition deletion convenor", r"nature of concern:.*course addition.*@"),
         (r"fees?.{0,30}(?:due|paid|payment)|(?:paid|payment).{0,25}fees?",
          "fees related queries accounts", r"nature of concern:.*fees related queries.*@"),
         (r"social media", "public relations social media", r"nature of concern:.*social media.*@"),
         (r"sports? (?:team|activities|office|officer)|(?:football|cricket|badminton|basketball).{0,28}team", "sports activities sports officer",
          r"nature of concern:.*sports activities.*@"),
     )),
    (r"hostels?|roommates?|my (?:hostel )?room|residence halls?|hall[s]? of residence|hor",
     "hostel halls residence", r"hostel|halls? of residence", (
         (r"(?:lost|missing|misplaced|lost my|misplaced my) (?:room )?keys?|keys? (?:is )?(?:lost|missing)",
          "lost key fine new lock", r"lost key|loss of .{0,15}key"),
         (r"parapets?|(?:sit|sitting|chill).{0,42}railings?", "unsafe railings", r"parapets?|unsafe areas"),
         (r"drill\w*|alter\w* (?:my |the )?room|civil works",
          "structural modification drilling", r"drilling|structural modifications"),
         (r"pets?|stray (?:cats?|dogs?|animals?)|kitten|pupp(?:y|ies)|(?:keep|bring|adopt) (?:my |a )?(?:cat|dog)",
          "pets stray animals", r"no pets|stray (?:cats|dogs|animals)"),
         (r"cook(?:ing)?|induction(?! (?:program|session|ceremony))|stove|kettle|hot plate|heater",
          "cooking prohibited appliances", r"no cooking|prohibited high.power|high power.consuming"),
         (r"cards for money|gambl\w*|betting", "gambling", r"gambling"),
         (r"noisy|loud (?:music|speakers?)|blasting music",
          "noise loud music", r"noisy music|noise|loud music"),
         (r"mattress\w*|gadda|beddi?ng", "room furnishings mattresses", r"mattress|bedding"),
         (r"cars?|bikes?|scooters?|motorcycles?|wheelers?", "vehicles cars scooters motorcycles",
          r"[24].wheelers|two.wheelers|four.wheelers"),
         (r"furniture|inventory", "furniture inventory", r"furniture|room inventory"),
         (r"snail mail|parcel|postal|letter posted|receive(?:d)? (?:a )?letter", "snail mail disposal", r"snail mail|mail disposal"),
         (r"(?:change|swap|switch) (?:my |our )?rooms?", "change rooms approval", r"change rooms|room switching"),
         (r"broke(?! .{0,16}(?:rule|law|policy))|damaged|stopped working|not working|doesn.t work",
          "damage complaint supervisor", r"damage reporting|complaint register|report.{0,35}supervisor"),
         (r"stay out|overnight|back (?:late|after)|return (?:late|after)|curfew",
          "curfew return campus leave intimation", r"curfew|leave intimation|night restrictions"),
     )),
    (r"elections?|polling|asking for votes|campaign\w*|sbg votes?",
     "student election", r"ec constitution|election|electoral", (
         (r"complain\w*|unfair|grievance\w*|dispute\w*",
          "complaints grievance cell", r"complaints? (?:regarding|against|with regard)|grievance cell"),
         (r"withdraw\w*|back out", "withdraw nomination", r"withdraw.{0,25}nomination|nomination withdrawal"),
         (r"part(?:y|ies)|treats?|brib\w*|intimidat\w*", "bribing voters parties treats",
          r"bribing of voters|parties or treats"),
         (r"caste|communal|religious", "caste communal votes", r"appeal to caste|castes and communities"),
         (r"campaign\w*|ask\w* (?:people )?for votes|canvass\w*",
          "campaigning polling", r"campaigning|election propaganda"),
     )),
    (r"dac|caught|punish\w*|penalt\w*|disciplin\w*|offen[cs]e",
     "disciplinary action punishment", r"disciplin|student conduct", (
         (r"forg\w*|sign\w* .{0,45}(?:name|behalf)", "forgery signatures", r"forgery|forging signatures"),
         (r"slap\w*|punch\w*|fight|assault", "physical assault violence", r"physical assault|physical violence"),
         (r"broke(?! .{0,16}(?:rule|law|policy))|damag\w*|destroy\w*", "damage destruction property", r"damage.{0,22}property|destruction of property"),
         (r"drink\w*|alcohol|liquor", "intoxicants alcohol", r"intoxicants|alcohol"),
         (r"loud music|noisy", "disturbance co-residents", r"disturbance to co.residents"),
     )),
)

# Compile once. A miss should never turn into a broad policy search.
_RULES = tuple(
    (re.compile(rf"\b(?:{domain})\b"), topic, heading,
     tuple((re.compile(rf"\b(?:{pattern})\b"), action, detail) for pattern, action, detail in rules))
    for domain, topic, heading, rules in _POLICIES
)


def policy_terms(q):
    if re.search(r"\b(?:ugc|nirf|naac|annual report|minutes of|statistics|survey|policy history|"
                 r"national elections?|parliamentary elections?|general knowledge|world cup)\b", q):
        return None
    if (re.search(r"\b(?:exam\w*|(?:end|in|mid)[ -]?sems?)\b", q)
            and re.search(r"\b(?:copying|copied|cheating)\b", q)
            and re.search(r"\b(?:marks?|punish\w*|zero|fail|consequences?|penalt\w*)\b", q)
            and not re.search(r"\b(?:company|placement|recruit\w*)\b", q)):
        return ("examination malpractices", "malpractices", "copying cancellation performance",
                r"copying.{0,120}cancellation|copying from papers")
    for domain, topic, heading, rules in _RULES:
        if "hostel" in topic and re.search(r"\b(?:library|study space|reading room)\b", q):
            continue
        if domain.search(q):
            for pattern, action, detail in rules:
                if pattern.search(q):
                    return topic, heading, action, detail
    return None
