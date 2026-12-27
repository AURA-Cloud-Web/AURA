"""English search words for a Romanised Hindi question, without a model call.

The planner normally translates a question before it is searched. When it fails
or is rate limited, the question is searched as typed, and the English documents
hold almost none of its words. This keeps the words the two languages share
(fees, hostel, names, course codes), translates common campus vocabulary and
drops the grammar around them. It is only a fallback: it does not read meaning.
The passage filter uses the same words, so that a question the planner left in
Hinglish is not required to find "kitne" or "hai" in an English page.
"""
import re

# Words that mark a question as Hinglish. None is an ordinary English word.
_MARKERS = frozenset(
    "hai hain hota hoti hote hoga hogi honge kya kab kaun kaunsa kaunsi kaunse konsa konsi konse "
    "kahan kaha kaise kaisa kaisi kitna kitni kitne kyu kyun kyon kisne kisko kiska kiski kiske kis "
    "mera meri mere mujhe mujhko mereko humko hume hamara hamare batao bataiye bata batana "
    "chahiye karna karne karu karun karo karte karta karti kare sakta sakte sakti milta milti milte "
    "milega milegi milenge nahi nahin agar lekin wala wali wale raha rahe rahi gaya gayi gaye "
    "liye baare bare unka unki uska uski iska iski apna apni apne".split()
)

_PHRASES = (
    (r"kam se kam", "minimum"),
    (r"(?:zyada|jyada|jada) se (?:zyada|jyada|jada)", "maximum"),
    (r"kitne (?:baje|bje)", "what time"),
    (r"kitne (?:din|dino)", "how many days"),
    # "fries kitne ke hai" asks for a price, not a count.
    (r"kitn[aei] (?:ka|ke|ki)(?= (?:hai|hain|h|he|tha|thi|the|milta|milti|milte|milega|aata|aati|aate)\b|[ ?.!]*$)", "price"),
    (r"(?:ka|ke|ki) rate", "price"),
    (r"kitne log", "how many"),
    (r"pais[ae] (?:wapas|vapas|wapis)", "refund"),
    (r"(?:wapas|vapas|wapis) pais[ae]", "refund"),
    (r"ke (?:baare|bare|baarey) (?:mein|me|main)", "about"),
    (r"kaun ?(?:kaun )?s[aei]", "which"),
    (r"(?:se|ke|is) (?:pehle|pahle)", "before"),
    (r"(?:baar baar|bar bar)", "often"),
    (r"toll free", "toll-free"),
)

_QUESTION_WORDS = {
    "kya": "what", "kab": "when", "kaun": "who is", "kisne": "who", "kahan": "where", "kaha": "where",
    "kidhar": "where", "kaise": "how", "kaisa": "how", "kaisi": "how", "kitna": "how much",
    "kitni": "how much", "kitne": "how many", "kyu": "why", "kyun": "why", "kyon": "why",
    "kaunsa": "which", "kaunsi": "which", "kaunse": "which", "konsa": "which", "konsi": "which",
    "konse": "which",
}

_WORDS = {
    word: english
    for english, words in {
        "fee": "paisa paise paisey rupaye rupaya kharcha kharch shulk",
        "my": "mera meri mere hamara hamare hamari apna apni apne",
        "pay": "bharna bharni bharne bharu bhar chukana dena dene deni",
        "rent": "kiraya kiraye bhada",
        "submit": "jama",
        "available": "milta milti milte milega milegi milenge milna milne uplabdh",
        "room": "kamra kamre kamro",
        "food": "khana khane khaana",
        "water": "paani pani",
        "electricity": "bijli",
        "girls women": "ladki ladkiyan ladkiyo ladkiyon",
        "boys men": "ladka ladke ladko ladkon",
        "exam": "pariksha imtihan imtihaan",
        "result marks": "natija",
        "study": "padhai padhna padhne padhte padh",
        "teach": "padhata padhate padhati padhaya padhane",
        "professor": "adhyapak shikshak",
        "student": "chhatra chatra vidyarthi",
        "book": "kitab kitabe kitaben kitaab",
        "holiday leave": "chhutti chutti chhuttiyan chuttiyan chhuttiya chuttiya avkash",
        "sick medical": "bimar beemar bimari beemari tabiyat",
        "medicine": "dawai dawa",
        "hospital": "aspatal",
        "vehicle": "gaadi gadi",
        "alcohol": "sharab daru daaru",
        "smoking": "sigret",
        "theft": "chori",
        "lost": "kho khoya gum",
        "complaint": "shikayat",
        "help": "madad sahayata",
        "job placement": "naukri",
        "rule": "niyam kanoon",
        "punishment penalty": "saza saja jurmana",
        "required": "zaruri zaroori jaruri jaroori",
        "not allowed": "mana",
        "closed stopped": "band bandh",
        "permission": "ijazat izazat anumati",
        "open": "khula khulta khulti khulte khuli",
        "timing": "samay",
        "late": "der",
        "night": "raat",
        "morning": "subah",
        "evening": "shaam sham",
        "day": "din dino",
        "week": "hafta hafte",
        "month": "mahina mahine",
        "year": "saal",
        "first": "pehla pehli pahla pahli",
        "last": "aakhri akhri aakhiri akhiri",
        "outside": "bahar baahar",
        "inside": "andar",
        "return": "lautna lautana wapas vapas wapis wapsi",
        "before": "pehle pahle",
        "after": "baad bad",
        "again": "dobara dubara",
        "second": "doosra doosri dusra dusri dusre doosre",
        "home": "ghar",
        "work": "kaam",
        "length": "lamba lambi lambai",
        "full": "poora poori pura puri poore pure",
        "people": "log logo logon",
        "distance": "door dur doori duri",
        "key": "chabi chaabi",
        "hours": "ghanta ghante ghanto",
        "breakfast": "nashta naashta",
        "lunch": "dopahar",
        "dinner": "raatri",
        "wrong": "galat",
        "corruption": "bhrashtachar bhrastachar",
        "items": "saman samaan saaman",
        "keep": "rakh rakhna rakhne rakhu",
        "smoke drink": "peena peene pee",
        "leave": "nikal nikalna nikalne",
        "tell inform": "batana bataana batane batau",
        "unconscious": "behosh",
        "sad counselling": "udaas udas pareshani",
        "sudden emergency": "achanak",
        "pocket": "jeb",
        "child": "bachcha bachche bacha bache",
        "person": "aadmi admi insaan",
        "name": "naam",
        "company": "kampani",
        "answer reply": "jawab jawaab",
        "question": "sawal sawaal",
        "river": "nadi",
        "blood": "khoon",
        "each": "har",
        "new": "naya nayi naye",
        "old": "purana purani purane",
        "big": "bada badi bade",
        "separate": "alag",
        "both": "dono",
        "together with": "saath sath",
        "reason": "wajah vajah karan",
        "missed": "chhut chhoot chhuta chhoota",
        "join": "judna judne",
        "meet": "milu miloon",
        "cat": "billi",
        "dog pet": "kutta kutte paal paalna",
        "stay": "rehna rehne rukna rukne ruk",
        "change": "badalna badalne badal badlna",
        "withdraw leave": "chhodna chhodne chodna chodne",
        "stop": "rokna",
        "less": "kam",
        "more maximum": "zyada jyada jada",
        "parents": "mata pita",
        "friend guest": "dost",
        "fight": "ladai jhagda",
        "harass": "pareshan",
        "ragging": "raging",
        "apply": "aavedan avedan",
        "admission": "dakhila daakhila pravesh",
        "eligibility": "yogyata",
        "subject course": "vishay",
        "address location": "pata",
        "number": "ginti",
        "list": "soochi suchi",
        "head": "mukhiya",
        "campus": "parisar",
        "library": "pustakalaya",
        "scholarship": "chhatravritti chatravritti",
        "without": "bina",
        "buy purchase": "kharidna kharidne kharid",
        "bring": "lana laana laa",
        "wear": "pehanna",
        "start": "shuru chalu",
        "end": "khatam khatm",
    }.items()
    for word in words.split()
}

# Grammar around the question. Some of these are English words too, so they are
# dropped only after the question is known to be Hinglish.
_GRAMMAR = _MARKERS | frozenset(
    "h ho hu hun hoon tha thi the ka ki ke ko se me mein main mai par pe pr to toh bhi hi aur ya na ne "
    "ye yeh wo woh vo is us in un isme usme koi kuch kuchh sab sabhi sirf bas abhi ab phir fir jab tab jo "
    "yaar bhai bhaiya sir ji plz pls please kar karke kiya kiye kro krna krne de do dedo lo le lena lene "
    "leni ja jaa jana jaana jaane jata jati jate aana aane aata aati sake saku sakun hue hui hua hone hona "
    "jaankari jankari janna jaanna pata chal chalega sakega agr mai tak wahan yahan waha yaha kyunki "
    "kon kis kisi ek baar baat sach bahut sahi theek thik accha acha waise aise jaise "
    "mil hamesha paas tarah kinare khud honi hone di diya diye denge doge bhool reh chhod chod jaldi".split()
)

# Forms of everyday verbs (hoga, padega, lagenge, jayega, karaya): none of them
# says what the question is about.
_VERB = re.compile(
    r"(?:kar|kr|ho|le|de|ja|jaa|aa|lag|pad|rakh|reh|bata|bula|maang|mang|mil|bol|puch|pooch|dikh|chal|chhod|"
    r"chod|baith|ruk|bhool|sak|ban|pakd|dila|dil|bhej|rah|soch|kara|laga|bana|bul)"
    r"(?:na|ne|ni|ta|te|ti|a|e|i|u|un|o|oge|ogi|ya|ye|yi|yo|ega|egi|enge|engi|yega|yegi|yenge|unga|ungi|"
    r"oonga|iye|iyega|iyo|wana|wane|wata|wate|ke|kar|r|aya|ayi|aye)",
    re.I,
)

# "samosa ka rate", "registrar ka naam": in a short question one small word is
# enough before these. A longer one is mostly English and is searched as typed.
_ASKED_FOR = re.compile(r"\bk[aei] (?:rate|price|naam|name|number|contact|e-?mail|timings?)\b", re.I)

# "puri" is also a dish: "dahi puri kitne ki hai" does not ask about "full".
_PURI = re.compile(r"\b(?:(dahi|pani|paani|sev|bhel) )?(puri|poori)\b", re.I)

_TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9'&./-]*")


def english_search_text(query):
    """The question as English search words, or None when it is not Hinglish."""
    text = " ".join(str(query or "").split())
    # At the end of a sentence "kya" only marks a yes/no question.
    tokens = [token.lower() for token in _TOKEN.findall(text)]
    # "ambulance ka number do campus ka" has no marker, only small words.
    if (not _MARKERS.intersection(tokens) and not (len(tokens) <= 10 and _ASKED_FOR.search(text))
            and sum(t in {"ka", "ki", "ke", "ko", "mein"} for t in tokens) < 2):
        return None
    text = re.sub(r"\bkya(?=\s*(?:[?.!,]|$))", " ", text, flags=re.I)
    for pattern, english in _PHRASES:
        text = re.sub(rf"\b{pattern}\b", f" {english} ", text, flags=re.I)
    asks_price = re.search(r"\bprice\b", text)
    dishes = {word.lower() for match in _PURI.finditer(text) if match[1] or asks_price
              for word in match.groups() if word}
    asked, words = [], []
    for token in _TOKEN.findall(text):
        token = token.rstrip(".-/'")
        word = token.lower()
        if word in dishes:
            words.append(token)
        elif word in _QUESTION_WORDS:
            asked.append(_QUESTION_WORDS[word])
        elif word in _WORDS:
            words.append(_WORDS[word])
        elif word not in _GRAMMAR and not _VERB.fullmatch(word):
            words.append(token)
    if not words:
        return None
    return " ".join(dict.fromkeys(asked[:1] + words))
