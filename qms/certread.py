"""인증서 PDF 읽기: 글자는 personal.pdftext(표준 라이브러리만)가 꺼내고, 여기서는 라벨 옆 값만 고른다.

저장하지 않는다. 읽은 값은 새 인증서 화면 칸을 채우고, 사람이 인증서와 맞춰 본 뒤 저장한다.
"""
import datetime
import re

from personal.pdftext import PdfError, text_lines  # noqa: F401  (PdfError는 뷰가 잡는다)

# 칸마다 라벨. 한 줄에 「인증번호 / Certificate No. :」처럼 둘이 나란히 오면 마지막 라벨 뒤를 값으로 본다
LABELS = {
    'cert_no': r'인증\s*서?\s*번호|등록\s*번호|Certificate\s*(?:No|Number|Registration\s*No)\.?|Registration\s*(?:No|Number)\.?|Cert\.\s*No\.?',
    'certifier': r'인증\s*기관|Certification\s*Body|Certified\s*by|Issued\s*by|Registrar',
    'scope': r'인증\s*범위|적용\s*범위|Scope(?:\s+of\s+(?:certification|registration|supply))?',
    'issued_on': r'발행\s*일(?:자)?|발급\s*일(?:자)?|(?<!최초)\s*인증\s*일(?:자)?|Issue\s*Date|Date\s+of\s+(?:issue|certification)|Issued\s+on|Effective\s*Date',
    'valid_until': r'유효\s*기[간한]|만료\s*일(?:자)?|Expiry\s*Date|Expiration\s*Date|Date\s+of\s+expiry|Valid\s*(?:until|to|thru|through)|Validity',
}
LABEL = {k: re.compile(rf'(?:{v})\s*[:：]?', re.I) for k, v in LABELS.items()}
ANY_LABEL = re.compile('|'.join(f'(?:{v})' for v in LABELS.values()), re.I)
# 라벨이 없을 때 이름으로 찾는 인증기관(앞에 있을수록 먼저)
BODIES = re.compile(r'한국표준협회|한국품질재단|한국경영인증원|한국생산성본부인증원|Bureau\s+Veritas|Intertek|'
                    r'\b(?:DNV|BSI|TÜV|TUV|SGS|LRQA|DQS|KSA|KFQ|KMAR|ICR|UL)\b')  # 약칭은 대문자·낱말 단위로만
MONTHS = {m: i + 1 for i, m in enumerate(('jan', 'feb', 'mar', 'apr', 'may', 'jun', 'jul', 'aug', 'sep', 'oct', 'nov', 'dec'))}
MON = r'(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?'
DATES = (
    (re.compile(r'(\d{4})\s*[-./년]\s*(\d{1,2})\s*[-./월]\s*(\d{1,2})'), lambda m: (m[1], m[2], m[3])),
    (re.compile(rf'(\d{{1,2}})(?:st|nd|rd|th)?\s+{MON},?\s+(\d{{4}})', re.I), lambda m: (m[3], MONTHS[m[2][:3].lower()], m[1])),
    (re.compile(rf'{MON}\s+(\d{{1,2}})(?:st|nd|rd|th)?,?\s+(\d{{4}})', re.I), lambda m: (m[3], MONTHS[m[1][:3].lower()], m[2])),
    # shortcut: 12.03.2027처럼 연도가 뒤면 유럽식 일.월로 본다(앞 수가 12보다 크면 그대로). 미국식 인증서가 오면 사람이 고친다
    (re.compile(r'(\d{1,2})[./-](\d{1,2})[./-](\d{4})'), lambda m: (m[3], m[1], m[2]) if int(m[2]) > 12 else (m[3], m[2], m[1])),
)
CERT_NO = re.compile(r'[A-Z0-9][A-Z0-9\-/.]*\d[A-Z0-9\-/.]*', re.I)


def _dates(text):
    """글 안의 날짜를 나온 차례대로."""
    found = []
    for rx, ymd in DATES:
        for m in rx.finditer(text):
            try:
                y, mo, d = (int(v) for v in ymd(m))
                found.append((m.start(), datetime.date(y, mo, d)))
            except ValueError:
                pass
    return [d for _, d in sorted(found, key=lambda t: t[0])]


def _after(lines, field):
    """라벨 뒤 값: 같은 줄 나머지, 비었으면 다음 줄. (값, 줄 번호)"""
    for i, line in enumerate(lines):
        ms = list(LABEL[field].finditer(line))
        if not ms:
            continue
        rest = line[ms[-1].end():].strip(' :：/|·-')
        rest = ANY_LABEL.split(rest)[0].strip(' :：/|·') if field in ('cert_no', 'certifier') else rest
        if not rest and i + 1 < len(lines) and not ANY_LABEL.search(lines[i + 1]):
            return lines[i + 1].strip(), i + 1
        return rest, i
    return '', None


def read_certificate(data, codes=()):
    """인증서 PDF → {standard(코드), cert_no, certifier, scope, issued_on, valid_until}. 못 찾은 칸은 None.

    codes: 고를 수 있는 인증 규격 코드. 글에 가장 먼저 나오는 것을 고른다(ISO9001:2015 → 'ISO9001'로 비교).
    """
    lines = [' '.join(t for _, _, t in cells) for cells in text_lines(data)]
    lines = [s for s in lines if s.strip()]
    out = dict.fromkeys(('standard', 'cert_no', 'certifier', 'scope', 'issued_on', 'valid_until'))

    flat = re.sub(r'[^0-9A-Z]', '', ' '.join(lines).upper())
    hits = []
    for code in codes:
        key = re.sub(r'[^0-9A-Z]', '', code.split(':')[0].upper())
        if key and key in flat:
            hits.append((flat.index(key), -len(key), code))
    out['standard'] = min(hits)[2] if hits else None

    no, _ = _after(lines, 'cert_no')
    m = CERT_NO.search(no)
    out['cert_no'] = m[0].rstrip('.') if m else None

    who, _ = _after(lines, 'certifier')
    if not who:
        hit = next((s for s in lines if BODIES.search(s)), '')
        who = hit if 0 < len(hit) <= 60 else (BODIES.search(hit)[0] if hit else '')
    out['certifier'] = who or None

    scope, _ = _after(lines, 'scope')
    out['scope'] = scope or None

    issued, _ = _after(lines, 'issued_on')
    valid, _ = _after(lines, 'valid_until')
    vd = _dates(valid)
    idates = _dates(issued)
    if vd:
        out['valid_until'] = vd[-1]  # 「2024.03.15 ~ 2027.03.14」는 끝 날짜
        if not idates and len(vd) > 1:
            idates = vd[:1]
    if idates:
        out['issued_on'] = idates[0]
    for k in ('issued_on', 'valid_until'):
        out[k] = out[k].isoformat() if out[k] else None
    return out
