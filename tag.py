"""
tag.py — Categoria Tag Heuer (arbitragem Japão → Brasil)
=========================================================
16/12/2026: entrou o S/el "Senna" (e os S/el cronógrafo CG11xx) a pedido do
Ezi, depois da análise do grupo Vintage House: no Brasil a mediana pedida é
~R$ 11.700 (5 de 21 vendidos); no Japão ~R$ 4.400. Teto de compra R$ 6.000.

Integra com o main.py igual ao jaeger.py: TAG_KEYWORDS entram na busca e cada
produto passa por tag_evaluate(), que devolve None (descartar) ou um dict.
"""

import re

from acessorios import eh_acessorio, normaliza

JPY_TO_BRL = 0.035

TAG_MAX_COMPRA_BRL = 6000
TAG_TETOS_BRL = {"S/el Senna": 6000}

TAG_KEYWORDS = ["タグホイヤー セナ", "tag heuer senna", "タグホイヤー セル クロノグラフ"]

_MARCA = ("tag heuer", "tagheuer", "タグホイヤー", "タグ・ホイヤー", "タグ ホイヤー", "heuer", "ホイヤー")
# Senna pelo nome, ou S/el cronógrafo pela referência (CG1110…CG1129)
_SENNA = re.compile(r"senna|セナ|ayrton|アイルトン|(?<![a-z0-9])cg11[0-2]\d")

FEMININO = ["レディース", "ladies", "lady's", "女性用", "婦人"]
FALSO = ["社外品", "aftermarket", "レプリカ", "replica", "偽物", "fake", "コピー"]
PECAS = ["部品取り", "パーツ", "文字盤のみ", "ケースのみ", "針のみ", "ベゼルのみ", "コマのみ"]
JUNK = ["不動", "動作不良", "要修理", "為修理", "ジャンク", "junk", "故障", "不具合", "破損", "難あり", "欠品"]
_REF_RE = re.compile(r"(?<![a-z0-9])(cg\d{4}(?:-\d)?|s\d{2}\.\d{3}|wg\d{4})", re.I)


def _brl(price_jpy):
    return int((price_jpy or 0) * JPY_TO_BRL)


def is_tag(t):
    return any(m in t for m in _MARCA)


def _linha(t):
    return "S/el Senna" if _SENNA.search(t) else None


def tag_evaluate(title, price_jpy, description="", is_auction=False):
    """Retorna None (descartar) ou { ref, linha, preco_brl, teto, classificacao }"""
    t = normaliza(title)
    if not is_tag(t):
        return None
    linha = _linha(t)
    if not linha:
        return None
    if eh_acessorio(t) or any(x in t for x in FEMININO + FALSO + PECAS):
        return None
    brl = _brl(price_jpy)
    teto = TAG_TETOS_BRL.get(linha, TAG_MAX_COMPRA_BRL)
    if brl <= 0 or brl > teto:
        return None
    if not is_auction and price_jpy < 57142:      # piso R$2.000 só no preço fixo
        return None
    m = _REF_RE.search(t)
    ref = m.group(1).upper() if m else None
    if any(x in t for x in JUNK):
        classificacao = "JUNK"
    elif brl <= teto * 0.6:
        classificacao = "PRIORIDADE"
    else:
        classificacao = "ANALISAR"
    return {"ref": ref, "linha": linha, "preco_brl": brl, "teto": teto, "classificacao": classificacao}
