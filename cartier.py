"""
cartier.py — Categoria Cartier (arbitragem Japão → Brasil)
===========================================================
Linhas (liga/desliga em CARTIER_LINHAS_ATIVAS):
  • Roadster                 — teto R$ 13.000   ← ativa (09/12/2026)
  • Panthère de Cartier      — teto R$ 8.400    ← ativa (16/12/2026)
  • Tank (Must, Solo...)     — teto R$ 11.800   (pausada em 20/12/2026)
  • Ronde (Solo, Must...)    — teto R$ 9.200    (pausada em 20/12/2026)
  • Chronoscaph 21 (Must 21) — teto R$ 6.000    (pausada)

16/12/2026: análise do grupo Vintage House (WhatsApp) mostrou Tank, Ronde e
Panthère vendendo bem no Brasil. O Ezi pediu teto 30% abaixo da mediana de
preço no Japão, pra só avisar quando aparecer barato:
  Tank Must ¥483.600 → R$16.900 × 0,7 ≈ R$11.800
  Ronde Solo ¥375.400 → R$13.100 × 0,7 ≈ R$9.200
  Panthère (painel do bot) R$12.060 × 0,7 ≈ R$8.400

Particularidades:
  - Panthère é majoritariamente FEMININO → aqui NÃO bloqueamos "ladies".
  - "Panthère" também é linha de JOIAS da Cartier → exigimos sinal de
    relógio no título e bloqueamos termos de joia.
  - Piso R$2.000 só para preço fixo (leilão livre, pega os 1円).
"""

import re

from acessorios import eh_acessorio, normaliza

JPY_TO_BRL = 0.035

PANTHERE_MAX_BRL = 8_400
TANK_MAX_BRL = 11_800
RONDE_MAX_BRL = 9_200
CHRONOSCAPH_MAX_BRL = 6_000
ROADSTER_MAX_BRL = 13_000

# 09/12/2026: Ezi pediu Cartier só Roadster, até R$ 13.000.
# 16/12/2026: + Panthère, Tank e Ronde (teto 30% abaixo do Japão).
# 20/12/2026: Tank e Ronde pausados a pedido do Ezi (pra religar, ponha o nome de volta).
CARTIER_LINHAS_ATIVAS = {"Roadster", "Panthère"}
_TETOS = {"Roadster": ROADSTER_MAX_BRL, "Panthère": PANTHERE_MAX_BRL,
          "Tank": TANK_MAX_BRL, "Ronde": RONDE_MAX_BRL,
          "Chronoscaph 21": CHRONOSCAPH_MAX_BRL}
# teto da busca na API = maior teto entre as linhas ativas
CARTIER_MAX_COMPRA_BRL = max(_TETOS[l] for l in CARTIER_LINHAS_ATIVAS)
PISO_FIXO_JPY = int(2000 / JPY_TO_BRL)   # ~R$2.000

# ── Keywords de busca (amplas — o filtro faz o resto) ──
_KEYWORDS_POR_LINHA = {
    "Roadster":       ["cartier roadster", "カルティエ ロードスター"],
    "Panthère":       ["cartier panthere", "カルティエ パンテール"],
    "Chronoscaph 21": ["cartier chronoscaph", "カルティエ クロノスカフ"],
    "Tank":           ["cartier tank", "カルティエ タンク", "カルティエ マストタンク"],
    "Ronde":          ["cartier ronde", "カルティエ ロンド"],
}
CARTIER_KEYWORDS = [k for l in _KEYWORDS_POR_LINHA if l in CARTIER_LINHAS_ATIVAS
                    for k in _KEYWORDS_POR_LINHA[l]]

# ── Identificação das linhas ──
PANTHERE_TERMS = ["panthere", "panthère", "パンテール", "パンテ－ル"]
CHRONO_TERMS = ["chronoscaph", "クロノスカフ", "クロノスカーフ"]
ROADSTER_TERMS = ["roadster", "ロードスター"]
TANK_RE = re.compile(r"tank|タンク")
RONDE_RE = re.compile(r"ronde|ロンド(?!ン)")

# ── Sinal de que é RELÓGIO (obrigatório no Panthère, que divide nome com joias) ──
WATCH_SIGNAL = ["腕時計", "時計", "watch", "クォーツ", "クオーツ", "quartz",
                "自動巻", "automatic", "sm", "mm", "lm", "文字盤", "ウォッチ"]

# ── Joias (Panthère de Cartier também é linha de joalheria) ──
JOIA = ["リング", "指輪", "ring", "ネックレス", "necklace", "ペンダント", "pendant",
        "ピアス", "イヤリング", "earring", "バングル", "bangle", "ブローチ", "brooch",
        "ブレスレット", "チャーム", "charm", "カフス"]

# (ACESSORIO removida — ver acessorios.py) 

# Só peça (o resto dos acessórios fica em acessorios.py)
PECAS = ["文字盤のみ", "ケースのみ", "針のみ", "部品取り", "パーツ"]

FALSO = ["レプリカ", "replica", "偽物", "fake", "コピー", "社外品", "aftermarket"]
FEMININO = ["レディース", "ladies", "lady's", "女性用", "婦人"]
JUNK = ["不動", "動作不良", "要修理", "為修理", "ジャンク", "junk", "故障",
        "不具合", "破損", "難あり", "欠品"]

_REF_RE = re.compile(r"\b(w[0-9a-z]{7}|wspn\d{4}|wjpn\d{4}|w2pn\d{4}|w25\d{3}|1[12]\d{4})\b", re.I)


def _brl(price_jpy):
    return int((price_jpy or 0) * JPY_TO_BRL)


def is_cartier(title):
    t = title.lower()
    return "cartier" in t or "カルティエ" in t


def linha_pausada(title):
    """True se o título é de uma linha Cartier desligada (mesma ordem do
    cartier_evaluate). Usado pra calar avisos de leilões já salvos."""
    t = normaliza(title or "")
    if not is_cartier(t):
        return False
    if any(x in t for x in ROADSTER_TERMS):   linha = "Roadster"
    elif any(x in t for x in PANTHERE_TERMS): linha = "Panthère"
    elif TANK_RE.search(t):                   linha = "Tank"
    elif RONDE_RE.search(t):                  linha = "Ronde"
    elif any(x in t for x in CHRONO_TERMS):   linha = "Chronoscaph 21"
    else:
        return False
    return linha not in CARTIER_LINHAS_ATIVAS


def cartier_evaluate(title, price_jpy, description="", is_auction=False):
    """
    Retorna None (descartar) ou dict:
      { linha, ref, preco_brl, classificacao }
    classificacao ∈ {PRIORIDADE, ANALISAR, JUNK}
    """
    t = normaliza(title)
    if not is_cartier(t):
        return None

    is_roadster = any(x in t for x in ROADSTER_TERMS)
    is_panthere = any(x in t for x in PANTHERE_TERMS)
    is_chrono = any(x in t for x in CHRONO_TERMS)
    is_tank = bool(TANK_RE.search(t))
    is_ronde = bool(RONDE_RE.search(t))
    if not (is_roadster or is_panthere or is_chrono or is_tank or is_ronde):
        return None

    # Bloqueios duros
    if eh_acessorio(t) or any(p in t for p in PECAS):
        return None
    if any(f in t for f in FALSO):
        return None

    if is_roadster:
        # Roadster: masculino (o SM é feminino → fora junto com "レディース")
        if any(f in t for f in FEMININO) or re.search(r"(?<![a-z])sm(?![a-z])", t):
            return None
        linha, teto = "Roadster", ROADSTER_MAX_BRL
    elif is_panthere:
        # Panthère divide nome com joias: exige sinal de relógio e bloqueia joia.
        if any(j in t for j in JOIA):
            return None
        if not any(w in t for w in WATCH_SIGNAL):
            return None
        linha, teto = "Panthère", PANTHERE_MAX_BRL
        # (feminino NÃO bloqueia no Panthère — é a maior parte do mercado)
    elif is_tank or is_ronde:
        # Tank/Ronde: modelos femininos (SM) vendem bem no Brasil → não bloqueia.
        if any(j in t for j in JOIA):
            return None
        if not any(w in t for w in WATCH_SIGNAL):
            return None
        linha = "Tank" if is_tank else "Ronde"
        teto = _TETOS[linha]
    else:
        # Chronoscaph é masculino: bloqueia feminino.
        if any(f in t for f in FEMININO):
            return None
        linha, teto = "Chronoscaph 21", CHRONOSCAPH_MAX_BRL

    if linha not in CARTIER_LINHAS_ATIVAS:
        return None

    brl = _brl(price_jpy)
    if brl <= 0 or brl > teto:
        return None
    if not is_auction and price_jpy < PISO_FIXO_JPY:
        return None

    m = _REF_RE.search(t)
    ref = m.group(1).upper() if m else None

    if any(j in t for j in JUNK):
        classificacao = "JUNK"
    elif brl <= teto * 0.6:
        classificacao = "PRIORIDADE"
    else:
        classificacao = "ANALISAR"

    return {"linha": linha, "ref": ref, "preco_brl": brl, "teto": teto,
            "classificacao": classificacao}
