"""
panerai.py — Categoria Panerai (arbitragem Japão → Brasil)
===========================================================
21/12/2026: qualquer modelo com anúncio até R$ 14.000, a pedido do Ezi.
No dia, os mais baratos no ZenMarket (PAM00005, PAM00505, Marina 42mm)
estavam entre R$ 14.000 e R$ 18.000: abaixo do teto aparece pouco, e um
preço fixo muito abaixo disso costuma ser réplica.

Integra com o main.py igual ao tag.py/jaeger.py.
"""

import re

from acessorios import SOFT, SOFT_PAPEL, classificar, normaliza

JPY_TO_BRL = 0.035

PANERAI_MAX_COMPRA_BRL = 14000
PANERAI_TETOS_BRL = {}          # teto específico por linha (vazio = todas usam o geral)

PANERAI_KEYWORDS = ["パネライ", "panerai", "パネライ ルミノール", "パネライ ラジオミール"]

_MARCA = ("panerai", "パネライ")
_LINHAS = [
    (("submersible", "サブマーシブル"), "Submersible"),
    (("radiomir", "ラジオミール"), "Radiomir"),
    (("luminor", "ルミノール"), "Luminor"),
]
_REF_RE = re.compile(r"(?<![a-z0-9])pam\s?(\d{3,5})(?!\d)")

# Pulseira/fecho feitos PARA Panerai (é a maior parte da busca) e genéricos
_PARA_PANERAI = re.compile(
    r"(?:パネライ|panerai)[\s)\]】」]*(?:\(?(?:パネライ|panerai)\)?[\s)\]】」]*)?"
    r"(?:用|対応|対応品|向け|互換|と互換|スタイル|タイプ|風|代用|にぴったり|ベルト|バンド|ストラップ|strap)"
    r"|for\s+panerai|(?:適用|対応)\s?[:】]|ラグ幅|ラグ間|取付幅|純正\s?(?:ベルト|バンド|尾錠|バックル|ストラップ)"
    r"|(?:ベルト|バンド|ストラップ|尾錠|バックル)\s?純正|腕時計パーツ|type\s?pan|タイプ\s?パン"
)
# Rolando Panerai (barítono): CD/DVD de ópera
_OPERA = re.compile(r"ローランド|rolando|歌劇|オペラ|(?<![a-z])(?:cd|dvd|lp|uhqcd|sacd)(?![a-z])")
FALSO = ["社外品", "aftermarket", "レプリカ", "replica", "偽物", "fake", "コピー", "ノーブランド",
         "デザイン", "ファンに", "mod ", "guide", "ガイド"]
JUNK = ["不動", "動作不良", "要修理", "為修理", "ジャンク", "junk", "故障", "不具合",
        "破損", "難あり", "訳あり", "欠品"]
# Preço fixo abaixo disso é suspeito de réplica: avisa, mas sem 🔥
SUSPEITO_PCT = 0.45

# Serviço, ferramenta e livro que usam o nome dos modelos
_NAO_RELOGIO = re.compile(r"加工します|加工致します|承り|開閉器|オープナー|工具|歴史|伝説|非売品|\d\s?冊|点セット"
                          r"|(?:ルミノール|ラジオミール|サブマーシブル|luminor|radiomir|尾錠|バックル)\s?用")
# Fala de pulseira/fecho: só é relógio se o título também descreve o relógio
_PULSEIRA = re.compile(r"ベルト|バンド|ストラップ|strap|尾錠|バックル|buckle")
_RELOGIO_INTEIRO = re.compile(r"自動巻|手巻|オートマ|automatic|クォーツ|クオーツ|quartz|文字盤|ダイヤル|保証書|箱・保|メンズ時計")
_OUTRA_MARCA = re.compile(r"casio|カシオ|seiko|セイコー|citizen|シチズン|rolex|ロレックス|omega|オメガ|invicta|インビクタ"
                          r"|u-boat|フランク|カルティエ|orient|オリエント|hamilton|ハミルトン|diesel|ディーゼル")


def _brl(price_jpy):
    return int((price_jpy or 0) * JPY_TO_BRL)


def is_panerai(t):
    return any(m in t for m in _MARCA)


def _linha(t):
    for termos, nome in _LINHAS:
        if any(x in t for x in termos):
            return nome
    return "Outros"


def _eh_relogio(titulo, t):
    if _PARA_PANERAI.search(t) or _OPERA.search(t) or any(x in t for x in FALSO):
        return False
    if _NAO_RELOGIO.search(t):
        return False
    tem_ref = bool(_REF_RE.search(t))
    if _OUTRA_MARCA.search(t) and not tem_ref:
        return False
    if _PULSEIRA.search(t) and not _RELOGIO_INTEIRO.search(t):
        return False
    cat, motivo = classificar(titulo)
    if cat != "relogio":
        # "PAM00299 箱 保証書 バンド" = relógio completo; sem referência, é só a caixa
        return tem_ref and cat == "peca" and motivo in SOFT + SOFT_PAPEL
    return tem_ref or _linha(t) != "Outros" or "腕時計" in t or "オフィチーネ" in t or "officine" in t


def panerai_evaluate(title, price_jpy, description="", is_auction=False):
    """Retorna None (descartar) ou { ref, linha, preco_brl, teto, classificacao }"""
    t = normaliza(title)
    if not is_panerai(t) or not _eh_relogio(title, t):
        return None
    linha = _linha(t)
    brl = _brl(price_jpy)
    teto = PANERAI_TETOS_BRL.get(linha, PANERAI_MAX_COMPRA_BRL)
    if brl <= 0 or brl > teto:
        return None
    if not is_auction and price_jpy < 57142:      # piso R$2.000 só no preço fixo
        return None
    m = _REF_RE.search(t)
    ref = f"PAM{int(m.group(1)):05d}" if m else None
    if any(x in t for x in JUNK):
        classificacao = "JUNK"
    elif not is_auction and brl < teto * SUSPEITO_PCT:
        classificacao = "ANALISAR"
    elif brl <= teto * 0.8:
        classificacao = "PRIORIDADE"
    else:
        classificacao = "ANALISAR"
    return {"ref": ref, "linha": linha, "preco_brl": brl, "teto": teto,
            "classificacao": classificacao}
