"""
acessorios.py — Classifica cada anúncio em RELÓGIO, PEÇA ou LIXO
================================================================
Usado por main.py (Bvlgari), omega.py, cartier.py, grand_seiko.py e jaeger.py.

    classificar(titulo) -> ("relogio" | "peca" | "lixo", motivo)

- relogio → segue pro módulo da marca (teto, classificação, alerta no grupo).
- peca    → peça e original da marca: peça de movimento (S部品, 巻真, コハゼ),
            bracelete/elo/fivela ORIGINAL, caixa, papéis, etiqueta. Vai pra
            aba "Peças e acessórios" do painel e, se CHAT_ID_PECAS estiver
            configurado, pra um grupo separado do Telegram.
- lixo    → descartado: pulseira compatível/genérica, ferramenta, livro,
            anúncio de jornal, brinde, bolsa, caneta, serviço de conserto,
            relógio homenagem, produto de várias marcas...

Histórico: as listas antigas barravam qualquer título com "ブレス"/"ベルト",
mas relógio completo vem anunciado assim ("純正ブレス・純正箱"). Por isso as
palavras ambíguas só contam quando o título NÃO tem sinal de relógio.
"""

import re
import unicodedata


def normaliza(texto):
    """Minúsculo + NFKC (ｍｍ→mm, ２→2, －→-, espaço largo→espaço)."""
    return unicodedata.normalize("NFKC", texto or "").lower()


# ─────────────────────────── LIXO (sempre descarta) ───────────────────────────
LIXO = [
    # pulseira/bracelete de terceiros ou genérico
    "互換", "汎用", "社外品", "社外製", "社外ゼンマイ", "非純正", "【対応】", "対応】",
    "ヒルシュ", "hirsch", "モレラート", "morellato", "swatch", "スウォッチ", "非 純正", "純正ではございません",
    "対応ベルト", "にぴったり", "向け】", "向け)", "替えストラップ",
    "for omega", "for speedmaster", "for seamaster", "for cartier", "for bvlgari",
    "for grand seiko", "スタイル メッシュ",
    # ferramentas / guarda / limpeza
    "工具", "ワインダー", "winder", "ワインディングマシーン", "保護フィルム",
    "クリーナー", "cleaner", "クラウンタイトニックス",
    "ルーペ", "loupe", "研磨機", "什器", "スノードーム", "snow globe", "snowglobe",
    # livro / revista / catálogo
    "冊子", "カタログ", "catalog", "マスターブック", "ブック", "book",
    "記念誌", "社史", "単行本", "文庫本", "書籍", "雑誌", "magazine", "mook", "写真集",
    "ムック", "読本", "ガイドブック", "洋書", "作品集", "豪華本", "図録", "アートブック",
    "同人誌", "ブランディング", "講義録",
    # serviço (conserto/revisão oferecido)
    "させて頂きます", "分解掃除", "熟練職人", "時計修理工房", "腕時計修理",
    "修理券", "ふるさと納税", "承ります",
    # anúncio impresso / brinde / roupa / tranqueira com a marca
    "広告", "新聞", "ノベルティ", "景品", "カフス", "cufflink", "ピンバッチ",
    "ピンバッジ", "バッジ", "badge", "ネクタイ", "タイピン", "キーホルダー",
    "keychain", "ステッカー", "sticker", "ポスター", "poster", "カレンダー",
    "calendar", "下敷き", "マグカップ", "mug", "タオル", "towel",
    "ぬいぐるみ", "フィギュア", "おもちゃ", "帽子", "ニット帽", "キャップ",
    "beanie", "tシャツ", "shirt", "パーカー", "ワッペン",
    "アロマ", "キャンドル", "candle", "エコバッグ", "トートバッグ", "バッグ", "bag",
    "ボールペン", "万年筆", "ペンケース", "fountain pen", "ballpoint",
    # relógio de parede / mesa com a marca
    "掛け時計", "掛時計", "置き時計", "置時計", "目覚まし時計", "壁掛け時計", "wall clock",
    # relógio genérico/homenagem que aparece na busca pela marca
    "オマージュ", "homage", "ファンに人気",
    # outros produtos da marca
    "サングラス", "sunglass", "財布", "wallet", "香水", "perfume", "スカーフ",
    "ネックレス", "necklace", "ペンダント", "ピアス", "イヤリング", "earring",
]

# Pulseira avulsa: é PEÇA se for original ("純正"), senão é LIXO (genérica)
PULSEIRA_AVULSA = [
    "時計バンド", "時計ベルト", "腕時計バンド", "腕時計ベルト", "腕時計ブレス",
    "替えベルト", "替えバンド", "交換用", "交換ベルト", "交換バンド",
    "ベルト交換", "バンド交換", "用 ベルト", "用ベルト", "ベルト用", "バンド用",
    "ウォッチバンド", "ベルトのみ", "バンドのみ", "ブレスのみ", "strap only",
    "band only", "ラバーベルト単体", "ベルト バンド", "バンド ベルト",
    "腕時計用", "時計用",
]

# ─────────────────────────── PEÇA (original / parte) ───────────────────────────
PECA = [
    # peças de movimento / caixa
    "部品", "パーツ", "巻真", "コハゼ", "カンヌキ", "オシドリ", "歯車", "テンプ",
    "ムーブメントのみ", "文字盤のみ", "針セット", "針のみ", "ケースのみ",
    "ベゼルのみ", "裏蓋のみ", "竜頭のみ", "リューズのみ", "風防のみ",
    # elos / fecho
    "調整駒", "調整コマ用", "コマ用", "駒用", "余りコマ", "余り駒", "純正コマ", "純正駒",
    "用コマ", "コマセット", "腕時計コマ", "時計コマ", "バンドピン", "ピン・パイプ",
    "パイプセット", "バネ棒", "ばね棒", "spring bar", "end piece", "エンドピース",
    "クラスプ取付", "バックル接続", "ベルト接続",
    # caixa / papéis / etiquetas sem relógio
    "他用", "等用",
    "空箱", "箱のみ", "box only", "保証書のみ", "カードケース", "取扱説明書と",
    "タグのみ", "プライスタグ", "商品タグ", "タッグ", "ギャランティのみ",
    "保証書ケース", "ケースセット", "説明書&", "説明書＆", "説明書のみ",
]

# Elo avulso ("2コマ", "半コマ", "駒2個"), código de bracelete Omega (1498/840),
# vidro/coroa vendidos sozinhos, largura de pulseira ("15mm幅") e "X用"
# ("オメガ用", "62グランドセイコー他用" = feito PARA o relógio X).
PECA_RE = re.compile(
    r"(?<!余り)(?:[0-9]+|半|一|二|三)\s*(?:コマ|駒)(?!付|あり)"
    r"|(?:コマ|駒)\s*[0-9]+\s*個"
    r"|(?:コマ|駒)[^\n]{0,8}?[0-9]+\s?mm"
    r"|(?:コマ|駒)[^\n]{0,10}?(?:セット|二つ|2つ)"
    r"|\b1\d{3}/\d{3}\b"
    r"|(?:風防|竜頭|龍頭|リューズ|プッシャー|裏蓋|ベゼル)[^\n]{0,20}?(?:未開封|のみ|単品)"
    r"|純正品[^\n]{0,25}?(?:風防|竜頭|龍頭|リューズ|プッシャー)"
    r"|(?<!ケース)(?<!ケース )(?<![0-9])[0-9]{2}\s?mm\s?幅"
    r"|(?:オメガ|omega|スピードマスター|speedmaster|シーマスター|seamaster|アクアテラ"
    r"|カルティエ|cartier|パンテール|クロノスカフ|ブルガリ|bvlgari|ディアゴノ|diagono"
    r"|スクーバ|scuba|アルミニウム|aluminium|グランドセイコー|ジャガールクルト)\s?(?:他)?用(?!品)"
)

# Ambíguas — pulseira/elo/fecho/peça: viram PEÇA só sem sinal forte (_FORTE)
SOFT = [
    "バンド", "ベルト", "ストラップ", "strap", "band", "ブレス", "bracelet",
    "尾錠", "バックル", "buckle", "clasp", "deployant", "中留",
    "駒", "コマ", "link", "スタンド", "stand", "ホルダー", "holder", "収納",
    "キット", "kit", "tool", "メンテナンス", "クリーニング", "カバー", "保護", "フィルム",
    "風防", "竜頭", "龍頭", "リューズ", "プッシャー", "裏蓋", "ムーブメント", "movement",
]
# Ambíguas — caixa/papéis/etiqueta: viram PEÇA só sem sinal de MOVIMENTO (_MOV).
# (uma referência no título não basta: "3511.50 ギャランティカード" é só o cartão)
SOFT_PAPEL = [
    "ボックス", "box", "箱", "時計ケース", "ウオッチケース", "ウォッチケース", "本用", "ジュエリーケース", "大型ケース", "ケースセット",
    "説明書", "保証書", "ギャランティ", "guarantee", "warranty",
]

# Sinal de que o anúncio descreve o RELÓGIO funcionando/inteiro
_MOV = re.compile(
    r"自動巻|手巻|クォーツ|クオーツ|quartz|automatic|オートマチック|電池式"
    r"|\bqz\b|\bat\b|at/|\bcal\.?\s?\d|キャリバー"
    r"|稼働|稼動|実働|動作品|動作確認|不動|ジャンク|電池交換|オーバーホール済|新品仕上"
    r"|メンズ腕時計|メンズウォッチ|ボーイズ|ユニセックス"
    r"|(?:黒|白|青|緑|ブラック|シルバー|ホワイト|ブルー|グレー|ゴールド|アイボリー|グリーン"
    r"|シャンパン|シェル|ネイビー|ピンク|レッド|赤|ブラウン)文字盤"
    r"|(?<![0-9a-z])[4-9][a-z0-9]{2,3}-[0-9a-z]{4}(?![0-9a-z])"   # calibre Seiko 9F82-0A10, 4420-9000
)
# Sinal forte = movimento OU referência OU "腕時計" (quando não é "腕時計ベルト" etc.)
_FORTE = re.compile(
    _MOV.pattern +
    r"|文字盤|ダイヤル|dial"
    r"|腕時計(?!\s?(?:用|ベルト|バンド|ブレス|ストラップ|コマ|駒))"
    r"|(?<!\d)\d{4}[.\-]\d{2}(?!\d)|(?<!\d)\d{3}\.\d{2}\.\d{2}"      # refs Omega 3510.50 / 231.10.42
    r"|\b(?:al|ac|sd|lcv|ch|bb|dg|scb)\s?\d{2}"                     # refs Bvlgari
    r"|\bw[0-9a-z]{7}\b|\bwspn\d{4}|\bwsct\d{4}"                    # refs Cartier
    r"|(?<![a-z0-9])sbg[a-z]\d{3}"                                  # refs Grand Seiko
)

# Produto de várias marcas ("時計ケース♪ロレックス オメガ ロンジン IWC...") = genérico
_MARCAS = ["ロレックス", "rolex", "オメガ", "omega", "ロンジン", "longines", "iwc",
           "カルティエ", "cartier", "ブルガリ", "bvlgari", "タグホイヤー", "tag heuer",
           "セイコー", "seiko", "パネライ", "panerai", "ブライトリング", "breitling",
           "チューダー", "tudor", "ジャガー", "jaeger", "シチズン", "citizen",
           "ゼニス", "zenith", "ウブロ", "hublot", "ハミルトン", "hamilton", "レマニア"]


# Peça "dura": vendida sozinha mesmo com referência/calibre no título
# ("6145-8000 竜頭", "社外ゼンマイ 5722A", "4420-9000 風防", "45GS シースルー裏蓋").
# Só é relógio se o título descreve o relógio inteiro (_INTEIRO) ou traz a
# referência do modelo (SBGX005, 3510.50...). "風防傷"/"竜頭交換済" = estado do relógio.
PECA_DURA = ["ゼンマイ", "竜頭", "龍頭", "リューズ", "風防", "裏蓋", "プッシャー", "ムーブメントカバー"]
_ESTADO_PECA = re.compile(r"(?:ゼンマイ|竜頭|龍頭|リューズ|風防|裏蓋|プッシャー)\s?(?:に|の)?\s?"
                          r"(?:小傷|傷|キズ|スレ|交換|欠け|割れ|曇り|くもり|研磨|磨き|新品交換)")
_INTEIRO = re.compile(
    r"自動巻|手巻|クォーツ|クオーツ|quartz|automatic|オートマチック|電池式|\bqz\b"
    r"|稼働|稼動|実働|動作品|動作確認|不動|ジャンク|電池交換|オーバーホール済|新品仕上"
    r"|メンズ腕時計|メンズウォッチ|ボーイズ|ユニセックス"
    r"|(?<![a-z0-9])sbg[a-z]\d{3}|(?<!\d)\d{4}\.\d{2}(?!\d)|(?<!\d)\d{3}\.\d{2}\.\d{2}"
)
_PARTES_FORNECIDAS = re.compile(r"(?:予備)?(?:パーツ|部品)(?:付|あり|つき)")


def _n_marcas(t):
    vistas = set()
    for m in _MARCAS:
        if m in t:
            vistas.add({"rolex": "ロレックス", "omega": "オメガ", "longines": "ロンジン",
                        "cartier": "カルティエ", "bvlgari": "ブルガリ", "tag heuer": "タグホイヤー",
                        "seiko": "セイコー", "panerai": "パネライ", "breitling": "ブライトリング",
                        "tudor": "チューダー", "jaeger": "ジャガー", "citizen": "シチズン",
                        "zenith": "ゼニス", "hublot": "ウブロ", "hamilton": "ハミルトン"}.get(m, m))
    return len(vistas)


def tem_sinal_forte(texto):
    return bool(_FORTE.search(normaliza(texto)))


def classificar(titulo):
    """('relogio' | 'peca' | 'lixo', termo que decidiu)."""
    t = normaliza(titulo)
    for w in LIXO:
        if w in t:
            return "lixo", w
    if _n_marcas(t) >= 4:
        return "lixo", "várias marcas"
    for w in PULSEIRA_AVULSA:
        if w in t:
            return ("peca", w) if "純正" in t else ("lixo", w)
    tp = _PARTES_FORNECIDAS.sub("", t)        # "予備パーツ付" = relógio com peças extras
    for w in PECA:
        if w in tp:
            return "peca", w
    m = PECA_RE.search(t)
    if m:
        return "peca", m.group(0)
    td = _ESTADO_PECA.sub("", t)
    for w in PECA_DURA:
        if w in td and not _INTEIRO.search(t):
            return "peca", w
    if not _MOV.search(t):
        for w in SOFT_PAPEL:
            if w in t:
                return "peca", w
    if not _FORTE.search(t):
        for w in SOFT:
            if w in t:
                return "peca", w
    return "relogio", None


def motivo_acessorio(titulo):
    """Compatibilidade: termo que tira o anúncio da categoria relógio (ou None)."""
    cat, motivo = classificar(titulo)
    return None if cat == "relogio" else motivo


def eh_acessorio(titulo):
    """True se NÃO é relógio (peça ou lixo) — os módulos de marca descartam."""
    return classificar(titulo)[0] != "relogio"


def eh_peca(titulo):
    return classificar(titulo)[0] == "peca"
