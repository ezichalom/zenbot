"""
jaeger.py — Categoria Jaeger-LeCoultre (arbitragem Japão → Brasil)
===================================================================
07/12/2026: começou com Club e Memovox (R$ 6.800); no mesmo dia o Ezi
ampliou pra QUALQUER modelo masculino até R$ 8.000.

Integra com o main.py igual ao omega.py/cartier.py: as JLC_KEYWORDS entram
na busca e cada produto passa por jlc_evaluate(), que devolve None
(descartar) ou um dict com linha, referência e classificação.
"""

import re

from acessorios import eh_acessorio, normaliza

JPY_TO_BRL = 0.035

# ── Teto de COMPRA (R$) — vale pra qualquer modelo ──
JLC_MAX_COMPRA_BRL = 8000
# Teto específico por linha (vazio = todas usam o teto geral acima)
JLC_TETOS_BRL = {}

# ── Keywords de busca ──
JLC_KEYWORDS = [
    # amplas (qualquer modelo até o teto — o filtro de preço vai na API)
    "jaeger lecoultre", "ジャガールクルト", "ジャガー・ルクルト", "lecoultre",
    # específicas, pra não perder Memovox/Club fora das 50 primeiras
    "ジャガールクルト メモボックス", "ジャガールクルト クラブ",
]

_MARCA = ("jaeger", "lecoultre", "le coultre", "ジャガールクルト", "ジャガー・ルクルト",
          "ジャガー ルクルト", "ジャガールクルト", "ルクルト")
_MEMOVOX = ("memovox", "メモボックス", "メモヴォックス", "メモボ")
_CLUB = ("club", "クラブ")
_LINHAS = [
    (_MEMOVOX, "Memovox"),
    (_CLUB, "Club"),
    (("reverso", "レベルソ"), "Reverso"),
    (("master", "マスター"), "Master"),
    (("polaris", "ポラリス"), "Polaris"),
    (("geophysic", "ジオフィジック"), "Geophysic"),
    (("rendez", "ランデヴー"), "Rendez-Vous"),
]

# ── Exclusões ──
JLC_FEMININO = ["レディース", "ladies", "lady's", "lady ", "女性用", "婦人"]
JLC_FALSO = ["社外品", "aftermarket", "レプリカ", "replica", "偽物", "fake", "コピー"]
JLC_PECAS = ["部品取り", "パーツ", "文字盤のみ", "ケースのみ", "針のみ", "ムーブメントのみ"]
# Memovox também é nome de despertador de mesa/viagem — não é relógio de pulso
JLC_NAO_PULSO = ["置時計", "置き時計", "目覚まし", "トラベルクロック", "travel alarm",
                 "travel clock", "desk clock", "クロック", "アトモス", "atmos",
                 "懐中時計", "pocket watch", "ペン", "万年筆", "カフス", "ネクタイ"]
JLC_JUNK = ["不動", "動作不良", "要修理", "為修理", "ジャンク", "junk", "故障", "不具合",
            "破損", "難あり", "欠品"]

# Referências modernas (Q1408420, 141.8.97, E855, K825...) — só pra exibir
_REF_RE = re.compile(r"\b(q\d{6,7}[a-z]?|\d{3}\.\d\.\d{2}(?:\.s)?|[ek]8[0-9]{2})\b")


def _brl(price_jpy):
    return int((price_jpy or 0) * JPY_TO_BRL)


def is_jlc(t):
    return any(m in t for m in _MARCA)


def _linha(t):
    for termos, nome in _LINHAS:
        if any(x in t for x in termos):
            return nome
    return "Outros"


def jlc_evaluate(title, price_jpy, description="", is_auction=False):
    """Retorna None (descartar) ou
       { ref, linha, preco_brl, teto, classificacao }"""
    t = normaliza(title)
    if not is_jlc(t):
        return None
    linha = _linha(t)
    if eh_acessorio(t):
        return None
    if any(x in t for x in JLC_NAO_PULSO + JLC_FEMININO + JLC_FALSO + JLC_PECAS):
        return None

    brl = _brl(price_jpy)
    teto = JLC_TETOS_BRL.get(linha, JLC_MAX_COMPRA_BRL)
    if brl <= 0 or brl > teto:
        return None
    # Piso R$2.000 só para PREÇO FIXO (leilão livre p/ pegar 1円 legítimos)
    if not is_auction and price_jpy < 57142:
        return None

    m = _REF_RE.search(t)
    ref = m.group(1).upper() if m else None

    if any(x in t for x in JLC_JUNK):
        classificacao = "JUNK"
    elif brl <= teto * 0.6:
        classificacao = "PRIORIDADE"
    else:
        classificacao = "ANALISAR"

    return {"ref": ref, "linha": linha, "preco_brl": brl, "teto": teto,
            "classificacao": classificacao}
