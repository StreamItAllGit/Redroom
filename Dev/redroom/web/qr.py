# @module: redroom.web.qr
# @purpose: Offline pure-Python ISO/IEC 18004 QR Code SVG generator (Byte Mode, ECC L, v1..6).
# @depends-on: typing
# @exports: encode_qr_matrix, generate_qr_svg
"""Offline pure-Python ISO/IEC 18004 QR Code SVG generator for LAN/PWA pairing."""

# (version, size, total_data_codewords, ec_codewords_per_block, num_blocks, alignment_centers)
_VERSION_SPECS: list[tuple[int, int, int, int, int, list[int]]] = [
    (1, 21, 19, 7, 1, []),
    (2, 25, 34, 10, 1, [6, 18]),
    (3, 29, 55, 15, 1, [6, 22]),
    (4, 33, 80, 20, 1, [6, 26]),
    (5, 37, 108, 26, 1, [6, 30]),
    (6, 41, 136, 18, 2, [6, 34]),
]

_GF_EXP = [0] * 512
_GF_LOG = [0] * 256


def _init_gf256() -> None:
    x = 1
    for i in range(255):
        _GF_EXP[i] = x
        _GF_LOG[x] = i
        x <<= 1
        if x & 0x100:
            x ^= 0x11D
    for i in range(255, 512):
        _GF_EXP[i] = _GF_EXP[i - 255]


_init_gf256()


def _gf_mul(a: int, b: int) -> int:
    if a == 0 or b == 0:
        return 0
    return _GF_EXP[_GF_LOG[a] + _GF_LOG[b]]


def _rs_generator_poly(degree: int) -> list[int]:
    poly = [1]
    for i in range(degree):
        root = _GF_EXP[i]
        nxt = [0] * (len(poly) + 1)
        for j, coeff in enumerate(poly):
            nxt[j] ^= coeff
            nxt[j + 1] ^= _gf_mul(coeff, root)
        poly = nxt
    return poly


def _rs_encode(data: list[int], ec_len: int) -> list[int]:
    gen = _rs_generator_poly(ec_len)
    rem = [0] * ec_len
    for byte in data:
        factor = byte ^ rem[0]
        rem = [*rem[1:], 0]
        if factor != 0:
            for j in range(ec_len):
                rem[j] ^= _gf_mul(gen[j + 1], factor)
    return rem


def _format_bits_level_l(mask_id: int) -> int:
    # Level L = 0b01
    data = (0b01 << 3) | (mask_id & 0b111)
    rem = data << 10
    for i in range(14, 9, -1):
        if rem & (1 << i):
            rem ^= 0x537 << (i - 10)
    return ((data << 10) | rem) ^ 0x5412


def encode_qr_matrix(text: str) -> list[list[bool]]:
    """Encodes a UTF-8 string (up to 134 bytes) into a boolean 2D QR module matrix."""
    payload = (text or "").encode("utf-8")
    if len(payload) > 134:
        payload = payload[:134]

    spec = None
    for s in _VERSION_SPECS:
        # Byte mode header = 4 bits, length = 8 bits => 1.5 bytes overhead
        if len(payload) + 2 <= s[2]:
            spec = s
            break
    if spec is None:
        spec = _VERSION_SPECS[-1]

    _ver, size, total_data, ec_per_block, num_blocks, align_coords = spec

    # 1. Bitstream construction (Byte Mode 0100 + 8-bit count)
    bits: list[int] = [0, 1, 0, 0]
    for shift in range(7, -1, -1):
        bits.append((len(payload) >> shift) & 1)
    for b in payload:
        for shift in range(7, -1, -1):
            bits.append((b >> shift) & 1)

    max_bits = total_data * 8
    terminator = min(4, max_bits - len(bits))
    bits.extend([0] * terminator)
    while len(bits) % 8 != 0:
        bits.append(0)

    codewords: list[int] = []
    for idx in range(0, len(bits), 8):
        val = 0
        for bit in bits[idx : idx + 8]:
            val = (val << 1) | bit
        codewords.append(val)

    pad_bytes = (0xEC, 0x11)
    p_idx = 0
    while len(codewords) < total_data:
        codewords.append(pad_bytes[p_idx % 2])
        p_idx += 1

    # 2. Reed-Solomon ECC & block interleaving
    block_len = total_data // num_blocks
    data_blocks: list[list[int]] = []
    ec_blocks: list[list[int]] = []
    for b_i in range(num_blocks):
        chunk = codewords[b_i * block_len : (b_i + 1) * block_len]
        data_blocks.append(chunk)
        ec_blocks.append(_rs_encode(chunk, ec_per_block))

    final_bytes: list[int] = []
    for col in range(block_len):
        for b_i in range(num_blocks):
            final_bytes.append(data_blocks[b_i][col])
    for col in range(ec_per_block):
        for b_i in range(num_blocks):
            final_bytes.append(ec_blocks[b_i][col])

    stream_bits: list[int] = []
    for byte in final_bytes:
        for shift in range(7, -1, -1):
            stream_bits.append((byte >> shift) & 1)

    # 3. Build function patterns & reservation map
    matrix: list[list[bool | None]] = [[None] * size for _ in range(size)]
    reserved: list[list[bool]] = [[False] * size for _ in range(size)]

    def _set_func(r: int, c: int, dark: bool) -> None:
        if 0 <= r < size and 0 <= c < size:
            matrix[r][c] = dark
            reserved[r][c] = True

    def _place_finder(top: int, left: int) -> None:
        for dr in range(-1, 8):
            for dc in range(-1, 8):
                r, c = top + dr, left + dc
                if 0 <= r < size and 0 <= c < size:
                    in_outer = 0 <= dr <= 6 and 0 <= dc <= 6
                    on_border = dr in (0, 6) or dc in (0, 6)
                    in_core = 2 <= dr <= 4 and 2 <= dc <= 4
                    _set_func(r, c, bool(in_outer and (on_border or in_core)))

    _place_finder(0, 0)
    _place_finder(0, size - 7)
    _place_finder(size - 7, 0)

    # Alignment patterns
    for ar in align_coords:
        for ac in align_coords:
            if (ar == 6 and ac == 6) or (ar == 6 and ac == size - 7) or (ar == size - 7 and ac == 6):
                continue
            for dr in range(-2, 3):
                for dc in range(-2, 3):
                    dark = max(abs(dr), abs(dc)) in (0, 2)
                    _set_func(ar + dr, ac + dc, dark)

    # Timing patterns
    for i in range(8, size - 8):
        if not reserved[6][i]:
            _set_func(6, i, (i % 2) == 0)
        if not reserved[i][6]:
            _set_func(i, 6, (i % 2) == 0)

    # Dark module & format areas reservation
    _set_func(size - 8, 8, True)
    for i in range(9):
        if not reserved[8][i]:
            reserved[8][i] = True
            matrix[8][i] = False
        if not reserved[i][8]:
            reserved[i][8] = True
            matrix[i][8] = False
    for i in range(8):
        reserved[8][size - 1 - i] = True
        matrix[8][size - 1 - i] = False
    for i in range(7):
        reserved[size - 1 - i][8] = True
        matrix[size - 1 - i][8] = False

    # 4. Zig-zag data module placement + Mask 0 ((r + c) % 2 == 0)
    bit_idx = 0
    upward = True
    col = size - 1
    while col > 0:
        if col == 6:
            col -= 1
        rows = range(size - 1, -1, -1) if upward else range(size)
        for r in rows:
            for dc in (0, 1):
                c = col - dc
                if not reserved[r][c]:
                    bit = stream_bits[bit_idx] if bit_idx < len(stream_bits) else 0
                    bit_idx += 1
                    dark = bool(bit)
                    if (r + c) % 2 == 0:
                        dark = not dark
                    matrix[r][c] = dark
        upward = not upward
        col -= 2

    # 5. Write 15-bit format info for ECC Level L, Mask 0
    fmt = _format_bits_level_l(0)
    tl_coords = [
        (0, 8),
        (1, 8),
        (2, 8),
        (3, 8),
        (4, 8),
        (5, 8),
        (7, 8),
        (8, 8),
        (8, 7),
        (8, 5),
        (8, 4),
        (8, 3),
        (8, 2),
        (8, 1),
        (8, 0),
    ]
    for bit_pos, (r, c) in enumerate(tl_coords):
        matrix[r][c] = bool((fmt >> bit_pos) & 1)

    split_coords = [
        (8, size - 1),
        (8, size - 2),
        (8, size - 3),
        (8, size - 4),
        (8, size - 5),
        (8, size - 6),
        (8, size - 7),
        (8, size - 8),
        (size - 7, 8),
        (size - 6, 8),
        (size - 5, 8),
        (size - 4, 8),
        (size - 3, 8),
        (size - 2, 8),
        (size - 1, 8),
    ]
    for bit_pos, (r, c) in enumerate(split_coords):
        matrix[r][c] = bool((fmt >> bit_pos) & 1)

    return [[bool(cell) for cell in row] for row in matrix]


def generate_qr_svg(text: str, quiet_zone: int = 4) -> str:
    """Renders an accessible, crisp vector `<svg>` QR code with a white quiet zone for mobile cameras."""
    mat = encode_qr_matrix(text)
    n = len(mat)
    total = n + quiet_zone * 2
    path_parts: list[str] = []
    for r, row in enumerate(mat):
        y = r + quiet_zone
        for c, dark in enumerate(row):
            if dark:
                x = c + quiet_zone
                path_parts.append(f"M{x},{y}h1v1h-1z")
    d_attr = "".join(path_parts)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {total} {total}" '
        f'width="188" height="188" shape-rendering="crispEdges" role="img" '
        f'aria-label="QR code for remote Redroom pairing">'
        f'<rect width="{total}" height="{total}" rx="2" fill="#ffffff"/>'
        f'<path d="{d_attr}" fill="#090e17"/>'
        f"</svg>"
    )
