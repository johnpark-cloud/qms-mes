"""급여명세 PDF에서 글자와 위치를 뽑아 「항목 → 금액」을 읽는다. 표준 라이브러리만 쓴다(새 의존성 금지).

shortcut: 글꼴 폭 표(/W·/Widths)를 읽지 않고 글자 폭을 어림한다. 칸이 잘못 붙거나 갈라지는 명세서가 나오면 폭 표를 읽게 고친다.
빈 사용자 암호(소유자 암호만)로 잠긴 RC4 PDF는 풀어 읽는다. 암호를 물어야 열리는 PDF·AES PDF·스캔 이미지 PDF는 읽지 못한다(오류 문구로 알린다).
"""
import hashlib
import re
import zlib

MAX_STREAM = 20 * 1024 * 1024  # 압축 폭탄 막기: 스트림 하나를 풀어 이만큼 넘으면 멈춘다


class PdfError(Exception):
    pass


# ---------- 객체 ----------

class Ref:
    __slots__ = ('num',)

    def __init__(self, num):
        self.num = num


class Name(str):
    pass


class Op(str):
    pass


_WS = b' \t\r\n\x0c\x00'
_DELIM = b'()<>[]{}/%'
_NUM = re.compile(rb'[+-]?(\d+\.?\d*|\.\d+)')


def _lex(data, i=0):
    """PDF 토큰을 (값, 다음 위치)로 하나씩 낸다."""
    n = len(data)
    while i < n:
        c = data[i]
        if c in _WS:
            i += 1
        elif c == 0x25:  # % 주석
            while i < n and data[i] not in b'\r\n':
                i += 1
        elif c == 0x28:  # ( 문자열
            out, depth, i = bytearray(), 1, i + 1
            while i < n:
                c = data[i]
                if c == 0x5c:  # \
                    i += 1
                    e = data[i:i + 1]
                    if e in b'01234567' and e:
                        j = i
                        while j < n and j < i + 3 and data[j] in b'01234567':
                            j += 1
                        out.append(int(data[i:j], 8) & 0xff)
                        i = j
                        continue
                    if e in b'\r\n':  # 줄 이음
                        i += 2 if data[i:i + 2] == b'\r\n' else 1
                        continue
                    out += {b'n': b'\n', b'r': b'\r', b't': b'\t', b'b': b'\b', b'f': b'\f'}.get(e, e)
                    i += 1
                    continue
                if c == 0x28:
                    depth += 1
                elif c == 0x29:
                    depth -= 1
                    if depth == 0:
                        i += 1
                        break
                out.append(c)
                i += 1
            yield bytes(out), i
        elif data[i:i + 2] == b'<<':
            yield Op('<<'), i + 2
            i += 2
        elif data[i:i + 2] == b'>>':
            yield Op('>>'), i + 2
            i += 2
        elif c == 0x3c:  # <hex>
            j = data.index(b'>', i)
            h = re.sub(rb'[^0-9A-Fa-f]', b'', data[i + 1:j])
            yield bytes.fromhex((h + b'0' if len(h) % 2 else h).decode()), j + 1
            i = j + 1
        elif c in b'[]{}':
            yield Op(chr(c)), i + 1
            i += 1
        elif c == 0x2f:  # /이름
            j = i + 1
            while j < n and data[j] not in _WS and data[j] not in _DELIM:
                j += 1
            name = re.sub(rb'#([0-9A-Fa-f]{2})', lambda m: bytes([int(m.group(1), 16)]), data[i + 1:j])
            yield Name(name.decode('latin-1')), j
            i = j
        else:
            m = _NUM.match(data, i)
            j = i
            while j < n and data[j] not in _WS and data[j] not in _DELIM:
                j += 1
            if j == i:
                j += 1  # 모르는 구분 문자는 건너뛴다
            elif m and m.end() == j:
                s = m.group().decode()
                yield (float(s) if '.' in s else int(s)), j
            else:
                yield Op(data[i:j].decode('latin-1')), j
            i = j


def _parse(tokens):
    """토큰 목록을 값 목록으로 묶는다(배열·사전·참조 'n g R')."""
    stack = [[]]
    for t in tokens:
        if isinstance(t, Op) and t in ('[', '<<'):
            stack.append([t])
        elif isinstance(t, Op) and t in (']', '>>') and len(stack) > 1:
            items = stack.pop()
            kind = items.pop(0)
            if kind == '<<':
                it = iter(items)
                stack[-1].append({k: v for k, v in zip(it, it) if isinstance(k, Name)})
            else:
                stack[-1].append(items)
        elif isinstance(t, Op) and t == 'R' and len(stack[-1]) >= 2 and all(isinstance(x, int) for x in stack[-1][-2:]):
            gen, num = stack[-1].pop(), stack[-1].pop()
            stack[-1].append(Ref(num))
        else:
            stack[-1].append(t)
    while len(stack) > 1:  # 닫히지 않은 괄호는 있는 데까지
        items = stack.pop()
        items.pop(0)
        stack[-1].append(items)
    return stack[0]


def _value(data):
    return (_parse(t for t, _ in _lex(data)) or [None])[0]


def _inflate(raw):
    d = zlib.decompressobj()
    try:
        out = d.decompress(raw, MAX_STREAM)
    except zlib.error:  # 깨진 스트림은 글자가 없는 것으로 본다
        return b''
    if d.unconsumed_tail:
        raise PdfError('PDF 안의 자료가 너무 큽니다.')
    return out


# ---------- 암호(표준 보안, RC4) ----------
# 급여 프로그램은 흔히 소유자 암호만 걸어 내보낸다: 뷰어는 빈 사용자 암호로 열고, 스트림은 RC4로 풀어야 읽힌다.
# shortcut: AES(V4 AESV2·V5)는 풀지 않는다(표준 라이브러리에 AES가 없음). 그런 명세서가 나오면 AES 복호를 더한다.

_PAD = bytes.fromhex('28BF4E5E4E758A4164004E56FFFA01082E2E00B6D0683E802F0CA9FE6453697A')
_LOCKED = '암호가 걸린 PDF는 읽을 수 없습니다. 암호를 푼 PDF로 다시 올려 주세요.'


def _rc4(key, data):
    S, j = list(range(256)), 0
    for i in range(256):
        j = (j + S[i] + key[i % len(key)]) % 256
        S[i], S[j] = S[j], S[i]
    i = j = 0
    out = bytearray()
    for c in data:
        i = (i + 1) % 256
        j = (j + S[i]) % 256
        S[i], S[j] = S[j], S[i]
        out.append(c ^ S[(S[i] + S[j]) % 256])
    return bytes(out)


def _file_key(enc, ids):
    """빈 사용자 암호로 파일 키를 만들고 /U로 맞는지 확인한다(PDF 표준 알고리즘 2·4·5)."""
    if not isinstance(enc, dict) or enc.get('Filter') != 'Standard' or not ids or not isinstance(ids[0], bytes):
        raise PdfError(_LOCKED)
    v, r, o, u, p = enc.get('V', 0), enc.get('R'), enc.get('O'), enc.get('U'), enc.get('P')
    n = enc.get('Length', 40) // 8
    if v == 4:
        cf = (enc.get('CF') or {}).get(enc.get('StmF')) or {}
        if cf.get('CFM') != 'V2':
            raise PdfError(_LOCKED)
        n = cf.get('Length', 16)
        n = n // 8 if n > 16 else n
    elif v not in (1, 2):
        raise PdfError(_LOCKED)
    if r not in (2, 3, 4) or not isinstance(o, bytes) or not isinstance(u, bytes) or not isinstance(p, int) or not 5 <= n <= 16:
        raise PdfError(_LOCKED)
    h = hashlib.md5(_PAD + o[:32] + (p & 0xffffffff).to_bytes(4, 'little') + ids[0]
                    + (b'\xff' * 4 if r == 4 and enc.get('EncryptMetadata') is False else b'')).digest()
    if r == 2:
        key = h[:5]
        ok = _rc4(key, _PAD) == u[:32]
    else:
        for _ in range(50):
            h = hashlib.md5(h[:n]).digest()
        key = h[:n]
        x = hashlib.md5(_PAD + ids[0]).digest()
        for i in range(20):
            x = _rc4(bytes(b ^ i for b in key), x)
        ok = x == u[:16]
    if not ok:
        raise PdfError('암호를 입력해야 열리는 PDF는 읽을 수 없습니다. 암호를 푼 PDF로 다시 올려 주세요.')
    return key


class Pdf:
    def __init__(self, data):
        if not data.startswith(b'%PDF'):
            raise PdfError('PDF 파일이 아닙니다.')
        self.objs, gens = {}, {}
        for m in re.finditer(rb'(?<![0-9])(\d+)\s+(\d+)\s+obj\b', data):
            start = m.end()
            end = data.find(b'endobj', start)
            if end < 0:
                continue
            body = data[start:end]
            s = re.search(rb'stream\r?\n', body)
            if s:
                head = _value(body[:s.start()])
                raw = body[s.end():]
                ln = head.get('Length') if isinstance(head, dict) else None
                raw = raw[:ln] if isinstance(ln, int) and ln <= len(raw) else raw[:raw.rfind(b'endstream')]
                self.objs[int(m.group(1))] = (head, raw)
            else:
                self.objs[int(m.group(1))] = _value(body)
            gens[int(m.group(1))] = int(m.group(2))
        enc = re.search(rb'/Encrypt\s+(\d+)\s+\d+\s+R', data)
        if enc or re.search(rb'/Encrypt\s', data):
            ids = [m.end() for m in re.finditer(rb'/ID\s*\[', data)]
            key = _file_key(self.objs.get(int(enc.group(1))) if enc else None,
                            _value(data[ids[-1] - 1:ids[-1] + 300]) if ids else None)
            for num, o in self.objs.items():  # 스트림만 푼다(글자는 모두 스트림 안에 있다)
                if isinstance(o, tuple) and isinstance(o[0], dict) and o[0].get('Type') != 'XRef':
                    k = hashlib.md5(key + num.to_bytes(3, 'little') + gens[num].to_bytes(2, 'little')).digest()
                    self.objs[num] = (o[0], _rc4(k[:min(len(key) + 5, 16)], o[1]))
        for num, o in list(self.objs.items()):  # 압축 객체 묶음(PDF 1.5)
            if isinstance(o, tuple) and isinstance(o[0], dict) and o[0].get('Type') == 'ObjStm':
                data = self.stream(o)
                first = o[0].get('First', 0)
                head = [t for t, _ in _lex(data[:first])]
                for k in range(0, len(head) - 1, 2):
                    nums = head[k], head[k + 1]
                    nxt = head[k + 3] if k + 3 < len(head) else len(data) - first
                    self.objs.setdefault(nums[0], _value(data[first + nums[1]:first + nxt]))

    def get(self, v):
        seen = 0
        while isinstance(v, Ref) and seen < 20:
            v, seen = self.objs.get(v.num), seen + 1
        return v

    def stream(self, o):
        head, raw = o
        filters = self.get(head.get('Filter'))
        filters = filters if isinstance(filters, list) else [filters] if filters else []
        for f in filters:
            if f == 'FlateDecode':
                raw = _inflate(raw)
            else:
                return b''  # 이미지 등 글자와 상관없는 압축
        return raw

    def pages(self):
        roots = [o for o in self.objs.values() if isinstance(o, dict) and o.get('Type') == 'Catalog']
        out = []

        def walk(node, inherited, depth=0):
            node = self.get(node)
            if not isinstance(node, dict) or depth > 30:
                return
            res = node.get('Resources', inherited)
            if node.get('Type') == 'Pages':
                for kid in self.get(node.get('Kids')) or []:
                    walk(kid, res, depth + 1)
            else:
                out.append((node, res))

        if roots:
            walk(roots[0].get('Pages'), None)
        return out


# ---------- 글꼴 ----------

def _cmap(data):
    m = {}
    width = 1
    for block in re.findall(rb'begincodespacerange(.*?)endcodespacerange', data, re.S):
        h = re.findall(rb'<([0-9A-Fa-f]+)>', block)
        if h:
            width = len(h[0]) // 2
    utf16 = lambda b: bytes.fromhex(b.decode()).decode('utf-16-be', 'ignore')  # noqa: E731
    for block in re.findall(rb'beginbfchar(.*?)endbfchar', data, re.S):
        for src, dst in re.findall(rb'<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]*)>', block):
            m[int(src, 16)] = utf16(dst)
    for block in re.findall(rb'beginbfrange(.*?)endbfrange', data, re.S):
        for lo, hi, dst in re.findall(rb'<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>\s*(<[0-9A-Fa-f]*>|\[[^\]]*\])', block):
            lo, hi = int(lo, 16), int(hi, 16)
            if hi - lo > 65535:
                continue
            if dst.startswith(b'['):
                for k, d in enumerate(re.findall(rb'<([0-9A-Fa-f]*)>', dst)):
                    m[lo + k] = utf16(d)
            else:
                base = bytes.fromhex(dst[1:-1].decode())
                for k in range(hi - lo + 1):
                    b = bytearray(base)
                    b[-1] = (b[-1] + k) & 0xff if b else 0
                    m[lo + k] = bytes(b).decode('utf-16-be', 'ignore')
    return m, width


class Font:
    def __init__(self, pdf, d):
        d = pdf.get(d) or {}
        self.two = d.get('Subtype') == 'Type0'
        self.map = {}
        tu = d.get('ToUnicode')
        if isinstance(tu, Ref) and isinstance(pdf.objs.get(tu.num), tuple):
            self.map, w = _cmap(pdf.stream(pdf.objs[tu.num]))
            self.two = self.two or w == 2

    def decode(self, b):
        if self.two:
            codes = [int.from_bytes(b[i:i + 2], 'big') for i in range(0, len(b) - 1, 2)]
        else:
            codes = list(b)
        return ''.join(self.map.get(c, chr(c) if not self.two and 32 <= c < 127 else '') for c in codes)


def _width(text, size):
    return sum(0.28 if ch in ' ,.:' else 0.55 if ord(ch) < 0x1100 else 1.0 for ch in text) * size


# ---------- 내용 스트림 ----------

def _mul(a, b):
    return [a[0] * b[0] + a[1] * b[2], a[0] * b[1] + a[1] * b[3],
            a[2] * b[0] + a[3] * b[2], a[2] * b[1] + a[3] * b[3],
            a[4] * b[0] + a[5] * b[2] + b[4], a[4] * b[1] + a[5] * b[3] + b[5]]


def _runs(pdf, content, res, ctm, out, depth=0):
    res = pdf.get(res) or {}
    fonts = {k: v for k, v in (pdf.get(res.get('Font')) or {}).items()}
    xobjs = pdf.get(res.get('XObject')) or {}
    cache = {}
    stack, args = [], []
    font, size, lead, hscale = None, 0, 0, 1
    tm = lm = [1, 0, 0, 1, 0, 0]
    tokens = _lex(content)
    for t, pos in tokens:
        if not isinstance(t, Op) or t in ('[', ']', '<<', '>>'):
            args.append(t)
            continue
        if t == 'BI':  # 인라인 이미지는 EI까지 건너뛴다
            for t2, _ in tokens:
                if t2 == 'EI':
                    break
            args = []
            continue
        a = _parse(args)
        args = []
        if t == 'q':
            stack.append(ctm)
        elif t == 'Q' and stack:
            ctm = stack.pop()
        elif t == 'cm' and len(a) == 6:
            ctm = _mul(a, ctm)
        elif t == 'BT':
            tm = lm = [1, 0, 0, 1, 0, 0]
        elif t == 'Tf' and len(a) == 2:
            if a[0] not in cache:
                cache[a[0]] = Font(pdf, fonts.get(a[0]))
            font, size = cache[a[0]], a[1]
        elif t == 'TL' and a:
            lead = a[0]
        elif t == 'Tz' and a:
            hscale = a[0] / 100
        elif t in ('Td', 'TD') and len(a) == 2:
            if t == 'TD':
                lead = -a[1]
            tm = lm = _mul([1, 0, 0, 1, a[0], a[1]], lm)
        elif t == 'Tm' and len(a) == 6:
            tm = lm = list(a)
        elif t in ('T*', "'", '"'):
            tm = lm = _mul([1, 0, 0, 1, 0, -lead], lm)
        if t in ('Tj', "'", '"', 'TJ') and font and a:
            parts = a[-1] if t == 'TJ' else [a[-1]]
            for p in parts if isinstance(parts, list) else []:
                if isinstance(p, (int, float)):
                    tm = _mul([1, 0, 0, 1, -p / 1000 * size * hscale, 0], tm)
                elif isinstance(p, bytes):
                    text = font.decode(p)
                    m = _mul(tm, ctm)
                    scale = (m[0] ** 2 + m[1] ** 2) ** 0.5 or 1
                    if text.strip():
                        out.append((m[4], m[5], size * scale, text))
                    tm = _mul([1, 0, 0, 1, _width(text, size) * hscale, 0], tm)
        elif t == 'Do' and a and depth < 5:
            x = pdf.objs.get(getattr(xobjs.get(a[0]), 'num', None))
            if isinstance(x, tuple) and x[0].get('Subtype') == 'Form':
                mtx = x[0].get('Matrix') or [1, 0, 0, 1, 0, 0]
                _runs(pdf, pdf.stream(x), x[0].get('Resources', res), _mul(mtx, ctm), out, depth + 1)


def _same_kind(a, b):  # 금액 칸과 글자 칸은 붙어 있어도 나눈다(오른쪽 정렬 금액 바로 옆 항목)
    num = lambda t: bool(re.fullmatch(r'[-−₩\d,.\s원]+', t.strip()))  # noqa: E731
    return num(a) == num(b) or not a.strip() or not b.strip()


def text_lines(data):
    """PDF 각 쪽의 글자를 위→아래 줄, 줄마다 왼쪽→오른쪽 칸 [(시작 x, 끝 x, 글자)]로 돌려준다."""
    pdf = Pdf(data)
    lines = []
    for page, res in pdf.pages():
        contents = pdf.get(page.get('Contents'))
        contents = contents if isinstance(contents, list) else [page.get('Contents')]
        content = b'\n'.join(pdf.stream(pdf.objs[c.num]) for c in contents
                             if isinstance(c, Ref) and isinstance(pdf.objs.get(c.num), tuple))
        runs = []
        _runs(pdf, content, res, [1, 0, 0, 1, 0, 0], runs)
        rows = []
        for x, y, size, text in sorted(runs, key=lambda r: (-r[1], r[0])):
            if rows and abs(rows[-1][0] - y) <= max(size, 1) * 0.4:
                rows[-1][1].append((x, size, text))
            else:
                rows.append([y, [(x, size, text)]])
        for _, cells in rows:
            merged = []
            for x, size, text in sorted(cells):
                if merged and x - merged[-1][2] < size * 0.3 and _same_kind(merged[-1][1], text):  # 붙어 있는 글자는 한 칸
                    px, ptext, _ = merged[-1]
                    merged[-1] = (px, ptext + (' ' if x - merged[-1][2] > size * 0.15 else '') + text, x + _width(text, size))
                else:
                    merged.append((x, text, x + _width(text, size)))
            lines.append([(x, end, text.strip()) for x, text, end in merged if text.strip()])
    if not any(lines):
        raise PdfError('PDF에서 글자를 찾지 못했습니다. 스캔한 이미지 PDF는 읽을 수 없습니다.')
    return lines


# ---------- 급여명세 읽기 ----------

AMOUNT = re.compile(r'^[-−]?₩?\s*\d{1,3}(,\d{3})+원?$|^[-−]?₩?\s*\d+원?$')
DEDUCT = re.compile(r'국민연금|건강보험|장기요양|고용보험|소득세|주민세|공제|가불|상조|조합비')  # PayslipDrawer.tsx와 같게
# 금액이 아닌 칸, 합계 칸은 항목으로 읽지 않는다
SKIP = re.compile(r'합계|총액|총계|^계$|소계|실수령|차인|실지급|지급액$|공제액$|사번|사원번호|번호|계좌|은행|주민|생년|입사|'
                  r'부서|직급|직위|성명|이름|일수|시간|근무일|지급일|귀속|기간|연도|년도|^월$|페이지|page', re.I)
MONTH = re.compile(r'(20\d{2})\s*[년.\-/]\s*(\d{1,2})\s*월?')


def _amount(s):
    s = s.replace(' ', '')
    if not AMOUNT.match(s):
        return None
    v = int(re.sub(r'[^\d]', '', s))
    return -v if s[0] in '-−' else v


def _label(s):
    s = re.sub(r'\s+', ' ', s).strip(' :：')
    return s if re.search(r'[가-힣A-Za-z]', s) and not SKIP.search(s) and len(s) <= 50 else None


def _split(x0, x1, t):  # 「식대 200,000」처럼 한 칸에 적힌 항목·금액을 나눈다
    m = re.fullmatch(r'(.*[가-힣A-Za-z)])\s*:?\s*([-−]?₩?[\d,]+원?)', t)
    if m and _amount(m.group(2)) is not None:
        mid = x0 + (x1 - x0) * len(m.group(1)) / len(t)
        return [(x0, mid, m.group(1)), (mid, x1, m.group(2))]
    return [(x0, x1, t)]


def read_payslip(data):
    """{'month': 'YYYY-MM' 또는 None, 'base_pay': 금액 또는 None, 'lines': [{kind, name, amount}]}"""
    lines = text_lines(data)
    found = []

    def add(name, value):
        if name and value and value > 0 and name not in [n for n, _ in found]:
            found.append((name, value))

    lines = [[c for x0, x1, t in row for c in _split(x0, x1, t)] for row in lines]
    for i, row in enumerate(lines):
        amounts = [_amount(t) for _, _, t in row]
        # 같은 줄: 항목 다음 칸이 금액
        for k in range(len(row) - 1):
            if amounts[k] is None and amounts[k + 1] is not None:
                add(_label(row[k][2]), amounts[k + 1])
        # 표: 항목만 있는 줄 바로 아래가 금액 줄이면 가운데가 가까운 칸끼리 짝
        if row and all(v is None for v in amounts) and i + 1 < len(lines):
            below = lines[i + 1]
            nums = [((x0 + x1) / 2, _amount(t)) for x0, x1, t in below]
            if sum(v is not None for _, v in nums) >= max(1, len(below) - 1):
                for c, v in nums:
                    if v is not None:
                        x0, x1, t = min(row, key=lambda cell: abs((cell[0] + cell[1]) / 2 - c))
                        add(_label(t), v)

    month = None
    texts = [t for row in lines for _, _, t in row]
    for t in [t for t in texts if re.search(r'급여|귀속|지급|명세', t)] + texts:  # 입사일 같은 날짜보다 머리말을 먼저
        m = MONTH.search(t)
        if m and 1 <= int(m.group(2)) <= 12:
            month = f'{m.group(1)}-{int(m.group(2)):02d}'
            break
    base = next((v for n, v in found if n.replace(' ', '') == '기본급'), None)
    items = [{'kind': 'MINUS' if DEDUCT.search(n) else 'PLUS', 'name': n, 'amount': str(v)}
             for n, v in found if n.replace(' ', '') != '기본급']
    items.sort(key=lambda r: r['kind'] == 'MINUS')  # 수당 먼저, 명세서 순서는 유지
    return {'month': month, 'base_pay': None if base is None else str(base), 'lines': items}
