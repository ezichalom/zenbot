"""
tag.py — Categoria Tag Heuer (arbitragem Japão → Brasil)
=========================================================
16/12/2026: entrou o S/el "Senna" (e os S/el cronógrafo CG11xx) a pedido do
Ezi, depois da análise do grupo Vintage House: no Brasil a mediana pedida é
~R$ 11.700 (5 de 21 vendidos); no Japão ~R$ 4.400. Teto de compra R$ 6.000.

21/12/2026: entrou o Aquaracer da geração antiga (até ~2020), depois da análise
do grupo Only Watches: usado completo, 41-43mm, sai por R$ 8.500-9.000 no
Brasil. Automático WAY20xx/WAY21xx/WAK21xx/WBD21xx e quartzo WAY10xx/WAY11xx.
A geração nova (Professional 200/300, Solargraph, refs WBP) fica de fora a
pedido do Ezi, e os 39mm ou menores também (valem menos de R$ 5.000 aqui).
Teto inicial R$ 4.500, para juntar preço do Japão por 1-2 semanas.

Integra com o main.py igual ao jaeger.py: TAG_KEYWORDS entram na busca e cada
produto passa por tag_evaluate(), que devolve None (descartar) ou um dict.
"""

import re

from acessorios import eh_acessorio, normaliza

JPY_TO_BRL = 0.035

TAG_MAX_COMPRA_BRL = 6000
TAG_TETOS_BRL = {"S/el Senna": 6000, "Aquaracer": 4500}

TAG_KEYWORDS = ["タグホイヤー セナ", "tag heuer senna", "タグホイヤー セル クロノグラフ",
                "タグホイヤー アクアレーサー", "tag heuer aquaracer"]

_MARCA = ("tag heuer", "tagheuer", "タグホイヤー", "タグ・ホイヤー", "タグ ホイヤー", "heuer", "ホイヤー")
# Senna pelo nome, ou S/el cronógrafo pela referência (CG1110…CG1129)
_SENNA = re.compile(r"senna|セナ|ayrton|アイルトン|(?<![a-z0-9])cg11[0-2]\d")

# Aquaracer da geração antiga, 41-43mm: automático WAY20/WAY21/WAK21/WBD21 e
# quartzo WAY10/WAY11. Sem referência no título, vale pelo nome, desde que
# não seja da geração nova.
_AQUA = re.compile(r"aquaracer|aqua racer|アクアレーサー")
_AQUA_REF_OK = re.compile(r"(?<![a-z0-9])(way20|way21|wak21|wbd21|way10|way11)\w*")
_AQUA_REF_ANY = re.compile(r"(?<![a-z0-9])(w[a-z]{2}\d{3}[0-9a-z])")
_AQUA_NOVO = re.compile(r"(?<![a-z0-9])wbp\d|professional|プロフェッショナル|プロ ?200|プロ ?300|solargraph|ソーラーグラフ|ソーラー")
_AQUA_PEQUENO = re.compile(r"(?<![0-9.])(2[6-9]|3[0-9])(\.\d)? ?mm")

FEMININO = ["レディース", "ladies", "lady's", "女性用", "婦人"]
FALSO = ["社外品", "aftermarket", "レプリカ", "replica", "偽物", "fake", "コピー"]
PECAS = ["部品取り", "パーツ", "文字盤のみ", "ケースのみ", "針のみ", "ベゼルのみ", "コマのみ"]
JUNK = ["不動", "動作不良", "要修理", "為修理", "ジャンク", "junk", "故障", "不具合", "破損", "難あり", "欠品"]
_REF_RE = re.compile(r"(?<![a-z0-9])(cg\d{4}(?:-\d)?|s\d{2}\.\d{3}|wg\d{4}|w[a-z]{2}\d{3}[0-9a-z])", re.I)


def _brl(price_jpy):
    return int((price_jpy or 0) * JPY_TO_BRL)


def is_tag(t):
    return any(m in t for m in _MARCA)


_AQUA_CRONO = re.compile(r"chrono|クロノ|(?<![a-z0-9])(cay|can|caf|cbp)\d")


def _aquaracer_ok(t):
    if _AQUA_NOVO.search(t) or _AQUA_PEQUENO.search(t) or _AQUA_CRONO.search(t):
        return False
    refs = _AQUA_REF_ANY.findall(t)
    if refs:
        return any(_AQUA_REF_OK.match(r) for r in refs)
    return True


def _linha(t):
    if _SENNA.search(t):
        return "S/el Senna"
    if _AQUA.search(t) and _aquaracer_ok(t):
        return "Aquaracer"
    return None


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
