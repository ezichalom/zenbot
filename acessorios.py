"""
acessorios.py — Detector único de acessório / não-relógio
=========================================================
Usado por main.py (Bvlgari), omega.py e cartier.py.

Problema que resolve: as listas antigas bloqueavam QUALQUER título com
"ブレス" (bracelete), "ベルト" (pulseira), "コマ" (elo), "メンテナンス" etc.
Só que relógio completo no Japão vem anunciado assim o tempo todo:
"シーマスター AT 純正ブレス・純正箱" (com bracelete e caixa originais),
"3513.50 調整コマあり" (com elos extras), "ノーメンテナンス還元価格".
Resultado: oportunidades boas sumiam sem aviso.

Regra nova, em 3 camadas:
  1. HARD   → sempre acessório (pulseira avulsa, "compatível com", "para
               relógio", winder, película, serviço de revisão, livro,
               anúncio de jornal, homenagem/réplica genérica...).
  2. N-ELOS → "2コマ", "半コマ", "※1コマ" = vende elo avulso.
  3. SOFT   → palavras ambíguas (ベルト, ブレス, バックル, 箱...) só
               bloqueiam se o título NÃO tiver sinal forte de relógio
               (movimento, "funcionando", mostrador, referência...).
"""

import re
import unicodedata

# 1) Sempre acessório / não é o relógio
HARD = [
    # pulseira / bracelete vendido avulso
    "時計バンド", "時計ベルト", "腕時計バンド", "腕時計ベルト", "腕時計ブレス",
    "腕時計用", "時計用", "替えベルト", "替えバンド", "替えストラップ",
    "交換用", "交換ベルト", "交換バンド", "ベルト交換", "バンド交換",
    "互換", "汎用", "社外品", "非純正", "純正ではございません",
    "対応ベルト", "にぴったり", "向け】", "向け)", "用 ベルト", "用ベルト",
    "ベルトのみ", "バンドのみ", "ブレスのみ", "strap only", "band only",
    "ベルト用", "バンド用", "ウォッチバンド", "非 純正", "腕時計コマ", "時計コマ",
    "ベルト バンド", "バンド ベルト",
    "for omega", "for speedmaster", "for seamaster", "for cartier", "for bvlgari",
    "ラバーベルト単体",
    # elos / peças de pulseira
    "調整駒用", "コマ用", "駒用", "余りコマ", "余り駒", "純正コマ", "純正駒",
    "用コマ", "コマセット", "バンドピン", "針セット", "針のみ",
    "ピン・パイプ", "パイプセット", "バネ棒", "ばね棒", "spring bar",
    "end piece", "エンドピース", "クラスプ取付", "バックル接続", "ベルト接続",
    # ferramentas / acessórios de guarda
    "工具", "ワインダー", "winder", "ワインディングマシーン", "保護フィルム",
    "クリーナー", "cleaner", "クラウンタイトニックス",
    # caixa / papéis / catálogo sem relógio
    "空箱", "箱のみ", "box only", "保証書のみ", "カードケース", "取扱説明書と",
    "冊子", "カタログ", "catalog", "マスターブック", "ブック", "book",
    "単行本", "文庫本", "書籍", "雑誌", "magazine", "mook", "写真集",
    "ムック", "読本", "ガイドブック", "洋書", "作品集", "豪華本", "図録", "アートブック",
    # serviço (revisão/conserto oferecido, não relógio à venda)
    "させて頂きます", "分解掃除", "熟練職人", "時計修理工房", "腕時計修理",
    "修理部品", "補修用",
    # anúncio impresso / brinde / joia / roupa / tranqueira
    "広告", "新聞", "ノベルティ", "景品", "カフス", "cufflink", "ピンバッチ",
    "ピンバッジ", "バッジ", "badge", "ネクタイ", "タイピン", "キーホルダー",
    "keychain", "ステッカー", "sticker", "ポスター", "poster", "カレンダー",
    "calendar", "下敷き", "マグカップ", "mug", "タオル", "towel",
    "ぬいぐるみ", "フィギュア", "おもちゃ", "帽子", "ニット帽", "キャップ",
    "beanie", "tシャツ", "shirt", "パーカー",
    # relógio genérico/homenagem que aparece na busca pela marca
    "オマージュ", "homage", "ファンに人気", "スタイル メッシュ",
    # outros produtos da marca que aparecem na busca
    "ワッペン", "修理券", "ふるさと納税", "点検",
    "サングラス", "sunglass", "財布", "wallet", "香水", "perfume", "スカーフ",
    "ネックレス", "necklace", "ペンダント", "ピアス", "イヤリング", "earring",
]

# 2) Elo avulso: "2コマ", "半コマ", "※1コマ", "駒2個", "コマ 駒 15mm 二つセット",
#    e "X用" ("オメガ用", "ディアゴノ用" = feito PARA o relógio X).
#    Não pega "余り1コマ付" / "調整コマあり" (relógio que vem com elos extras).
N_ELOS = re.compile(
    r"(?<!余り)(?:[0-9]+|半|一|二|三)\s*(?:コマ|駒)(?!付|あり)"
    r"|(?:コマ|駒)\s*[0-9]+\s*個"
    r"|(?:コマ|駒)[^\n]{0,8}?[0-9]+\s?mm"
    r"|(?:コマ|駒)[^\n]{0,10}?(?:セット|二つ|2つ)"
    r"|\b1\d{3}/\d{3}\b"                        # código de bracelete Omega (1498/840)
    # peça avulsa: vidro/coroa/pusher/fundo vendidos sozinhos
    r"|(?:風防|竜頭|龍頭|リューズ|プッシャー|裏蓋|ベゼル)[^\n]{0,20}?(?:未開封|のみ|単品)"
    r"|純正品[^\n]{0,25}?(?:風防|竜頭|龍頭|リューズ|プッシャー)"
    r"|(?<!ケース)(?<!ケース )(?<![0-9])[0-9]{2}\s?mm\s?幅"   # "15mm幅" = largura de pulseira/fivela
    r"|(?:オメガ|omega|スピードマスター|speedmaster|シーマスター|seamaster|アクアテラ"
    r"|カルティエ|cartier|パンテール|クロノスカフ|ブルガリ|bvlgari|ディアゴノ|diagono"
    r"|スクーバ|scuba|アルミニウム|aluminium)\s?用(?!品)"
)

# 3) Ambíguas: só bloqueiam sem sinal forte de relógio
SOFT = [
    "バンド", "ベルト", "ストラップ", "strap", "band", "ブレス", "bracelet",
    "尾錠", "バックル", "buckle", "clasp", "deployant", "中留",
    "駒", "コマ", "link",
    "スタンド", "stand", "ホルダー", "holder", "収納",
    "ボックス", "box", "箱", "キット", "kit", "tool", "メンテナンス",
    "クリーニング", "カバー", "保護", "フィルム", "説明書", "保証書",
    "風防", "竜頭", "龍頭", "リューズ", "プッシャー", "裏蓋",
]

# Sinal forte de que é o RELÓGIO completo
_FORTE = re.compile(
    r"自動巻|手巻|クォーツ|クオーツ|quartz|automatic|オートマチック"
    r"|\bqz\b|\bat\b|at/|\bcal\.?\s?\d|キャリバー"
    r"|稼働|稼動|動作品|動作確認|不動|ジャンク|電池交換"
    r"|文字盤|ダイヤル|dial"
    r"|腕時計(?!\s?(?:用|ベルト|バンド|ブレス|ストラップ|コマ|駒))"
    r"|(?<!\d)\d{4}[.\-]\d{2}(?!\d)|(?<!\d)\d{3}\.\d{2}\.\d{2}"      # refs Omega 3510.50 / 231.10.42
    r"|\b(?:al|ac|sd|lcv|ch|bb|dg|scb)\s?\d{2}"         # refs Bvlgari
    r"|\bw[0-9a-z]{7}\b|\bwspn\d{4}|\bwsct\d{4}"        # refs Cartier
)


def normaliza(texto):
    """Minúsculo + NFKC (ｍｍ→mm, ２→2, －→-, espaço largo→espaço)."""
    return unicodedata.normalize("NFKC", texto or "").lower()


def tem_sinal_forte(texto):
    return bool(_FORTE.search(normaliza(texto)))


def motivo_acessorio(titulo):
    """Devolve o termo que fez o título ser acessório, ou None se for relógio."""
    t = normaliza(titulo)
    for w in HARD:
        if w in t:
            return w
    m = N_ELOS.search(t)
    if m:
        return m.group(0)
    if not _FORTE.search(t):
        for w in SOFT:
            if w in t:
                return w
    return None


def eh_acessorio(titulo):
    return motivo_acessorio(titulo) is not None
