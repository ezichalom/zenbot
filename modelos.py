"""
modelos.py — Modelos que o Ezi/Lucas adicionam pelo Telegram
=============================================================
25/12/2026. Comandos (no grupo ou no privado do Ezi):

    /add Omega 2561.80 7000      adiciona (ou muda o teto, se já existir)
    /modelos                     lista
    /remover 2                   tira pelo número da lista (ou pelo nome/ref)

Ficam no banco (tabela modelos), então sobrevivem a redeploy. Um modelo com
REFERÊNCIA manda sobre o módulo da marca: 2531.80 entra mesmo com o resto do
Seamaster desligado em omega.py, e vale só o teto daqui.
"""

import re

from acessorios import eh_acessorio, normaliza

JPY_TO_BRL = 0.035
TETO_MIN, TETO_MAX = 2_000, 300_000     # R$ (abaixo de 2.000 o bot nem olha preço fixo)

# nome no painel: (termos que identificam a marca no título, nome em japonês pra busca)
MARCAS = {
    "Omega": (["omega", "オメガ", "seamaster", "シーマスター", "speedmaster", "スピードマスター"], "オメガ"),
    "Cartier": (["cartier", "カルティエ"], "カルティエ"),
    "Bvlgari": (["bvlgari", "bulgari", "ブルガリ"], "ブルガリ"),
    "Grand Seiko": (["grand seiko", "grandseiko", "グランドセイコー"], "グランドセイコー"),
    "Jaeger-LeCoultre": (["jaeger-lecoultre", "jaeger lecoultre", "jaeger", "lecoultre", "jlc", "ジャガールクルト", "ジャガー・ルクルト", "ジャガー ルクルト"], "ジャガールクルト"),
    "Tag Heuer": (["tag heuer", "tagheuer", "tag", "heuer", "タグホイヤー", "タグ・ホイヤー", "ホイヤー"], "タグホイヤー"),
    "Panerai": (["officine panerai", "panerai", "パネライ"], "パネライ"),
    "Rolex": (["rolex", "ロレックス"], "ロレックス"),
    "Tudor": (["tudor", "チューダー", "チュードル"], "チューダー"),
    "Breitling": (["breitling", "ブライトリング"], "ブライトリング"),
    "IWC": (["iwc"], "IWC"),
    "Zenith": (["zenith", "ゼニス"], "ゼニス"),
    "Longines": (["longines", "ロンジン"], "ロンジン"),
    "Chopard": (["chopard", "ショパール"], "ショパール"),
    "Hublot": (["hublot", "ウブロ"], "ウブロ"),
    "Girard-Perregaux": (["girard-perregaux", "girard perregaux", "ジラールペルゴ", "ジラール・ペルゴ"], "ジラールペルゴ"),
    "Baume & Mercier": (["baume & mercier", "baume mercier", "baume", "ボームメルシエ", "ボーム&メルシエ"], "ボーム&メルシエ"),
    "Montblanc": (["montblanc", "mont blanc", "モンブラン"], "モンブラン"),
    "Oris": (["oris", "オリス"], "オリス"),
    "Ebel": (["ebel", "エベル"], "エベル"),
    "Franck Muller": (["franck muller", "フランクミュラー", "フランク・ミュラー"], "フランクミュラー"),
    "Audemars Piguet": (["audemars piguet", "audemars", "オーデマピゲ", "オーデマ・ピゲ"], "オーデマピゲ"),
    "Patek Philippe": (["patek philippe", "patek", "パテックフィリップ", "パテック"], "パテックフィリップ"),
    "Vacheron Constantin": (["vacheron constantin", "vacheron", "ヴァシュロン", "バセロン"], "ヴァシュロンコンスタンタン"),
    "Blancpain": (["blancpain", "ブランパン"], "ブランパン"),
    "Bell & Ross": (["bell & ross", "bell ross", "ベル&ロス"], "ベル&ロス"),
    "Hermès": (["hermes", "hermès", "エルメス"], "エルメス"),
}

# Nomes de linha em japonês (a maioria dos anúncios vem em katakana).
NOMES_JP = {
    "black bay": "ブラックベイ", "seamaster": "シーマスター", "speedmaster": "スピードマスター",
    "aqua terra": "アクアテラ", "constellation": "コンステレーション", "planet ocean": "プラネットオーシャン",
    "de ville": "デビル", "railmaster": "レイルマスター", "submariner": "サブマリーナ",
    "datejust": "デイトジャスト", "explorer": "エクスプローラー", "oyster perpetual": "オイスターパーペチュアル",
    "pelagos": "ペラゴス", "ranger": "レンジャー", "prince": "プリンス", "navitimer": "ナビタイマー",
    "chronomat": "クロノマット", "colt": "コルト", "superocean": "スーパーオーシャン", "avenger": "アベンジャー",
    "portofino": "ポートフィノ", "portugieser": "ポルトギーゼ", "pilot": "パイロット", "aquatimer": "アクアタイマー",
    "ingenieur": "インヂュニア", "el primero": "エルプリメロ", "conquest": "コンクエスト", "master": "マスター",
    "luminor": "ルミノール", "radiomir": "ラジオミール", "monaco": "モナコ", "carrera": "カレラ",
    "formula 1": "フォーミュラ1", "link": "リンク", "autavia": "オータヴィア", "aquaracer": "アクアレーサー",
    "tank": "タンク", "santos": "サントス", "pasha": "パシャ", "roadster": "ロードスター", "ballon bleu": "バロンブルー",
    "calibre": "カリブル", "reverso": "レベルソ", "diagono": "ディアゴノ", "aluminium": "アルミニウム",
    "octo": "オクト", "ergon": "エルゴン", "mille miglia": "ミッレミリア", "happy sport": "ハッピースポーツ",
    "big bang": "ビッグバン", "classic fusion": "クラシックフュージョン", "arceau": "アルソー", "clipper": "クリッパー",
}

FEMININO = ["レディース", "レディス", "ladies", "lady's", "女性用", "婦人"]
FALSO = ["社外品", "aftermarket", "レプリカ", "replica", "偽物", "fake", "コピー"]
PECAS = ["部品取り", "パーツ", "文字盤のみ", "ケースのみ", "針のみ", "ベゼルのみ", "コマのみ", "箱のみ", "空箱"]
JUNK = ["不動", "動作不良", "要修理", "為修理", "ジャンク", "junk", "故障", "不具合", "破損", "難あり", "欠品"]

AJUDA = (
    "Para adicionar, mande marca, modelo e teto em reais (preço do anúncio):\n\n"
    "/add Omega 2561.80 7000\n"
    "/add Tudor Black Bay 58 12000\n\n"
    "Dá para mandar vários de uma vez, um por linha. Repetir um modelo muda o teto dele.\n\n"
    "/modelos mostra a lista\n"
    "/remover 2 tira o número 2 da lista\n\n"
    "Com a referência a busca sai bem mais limpa do que só com o nome."
)

_conn = None
_lista = []      # modelos em memória, na ordem da lista


class Erro(ValueError):
    """Mensagem pronta pra responder no Telegram."""


def iniciar(conn):
    global _conn
    _conn = conn
    conn.execute("""CREATE TABLE IF NOT EXISTS modelos (
        id INTEGER PRIMARY KEY AUTOINCREMENT, marca TEXT, nome TEXT, teto INTEGER,
        quem TEXT, chat TEXT, pendente INTEGER DEFAULT 1, UNIQUE(marca, nome))""")
    conn.commit()
    _carregar()


def _carregar():
    _lista.clear()
    for id_, marca, nome, teto, quem, chat, pend in _conn.execute(
            "SELECT id, marca, nome, teto, quem, chat, pendente FROM modelos ORDER BY id"):
        ref = _ref(nome)
        _lista.append({"id": id_, "marca": marca, "nome": nome, "teto": teto, "quem": quem,
                       "chat": chat, "pendente": bool(pend), "ref": ref,
                       "termos": _termos(marca, nome, ref), "keywords": _keywords(marca, nome, ref)})


def listar():
    return list(_lista)


def pendentes():
    return [m for m in _lista if m["pendente"]]


# ───────────────────────── interpretar o comando ─────────────────────────
def _ref(nome):
    """Referência dentro do nome ('Seamaster 2531.80' → '2531.80'), ou None.
    Precisa ter número e 4+ letras/números; '300m' e '41mm' não contam."""
    for w in nome.split():
        n = re.sub(r"[^a-z0-9]", "", w.lower())
        if len(n) >= 4 and re.search(r"\d", n) and not re.fullmatch(r"\d+(m|mm|atm)", n):
            return w
    return None


def _preco(txt):
    t = txt.lower().replace("r$", "").strip()
    m = re.fullmatch(r"(\d{1,3})(?:[.,]\d+)?(k|mil)", t)
    if m:
        return int(float(re.sub(r"k|mil", "", t).replace(",", ".")) * 1000)
    if re.fullmatch(r"\d{1,3}(\.\d{3})+(,00)?", t):
        return int(t.split(",")[0].replace(".", ""))
    return int(t) if re.fullmatch(r"\d+", t) else None


def _separa_marca(txt):
    t = txt.lower()
    melhor = None
    for marca, (termos, _) in MARCAS.items():
        for x in termos:
            if x in ("seamaster", "speedmaster"):       # isso é modelo, não marca
                continue
            if (t == x or t.startswith(x + " ")) and (not melhor or len(x) > melhor[1]):
                melhor = (marca, len(x))
    if melhor:
        return melhor[0], txt[melhor[1]:].strip()
    p = txt.split(None, 1)
    return p[0][:1].upper() + p[0][1:], p[1] if len(p) > 1 else ""


def interpretar(linha):
    """'Omega 2561.80 até 7.000' → ('Omega', '2561.80', 7000). Levanta Erro."""
    t = re.sub(r"\s+", " ", re.sub(r"r\$\s*", "", linha, flags=re.I)).strip()
    t = re.sub(r"\s(mil)$", r"\1", t, flags=re.I)
    partes = t.split(" ")
    teto = _preco(partes[-1]) if len(partes) >= 2 else None
    if teto is None:
        raise Erro(f"Faltou o teto em reais no fim de \"{linha}\". Exemplo: /add Omega 2561.80 7000")
    resto = re.sub(r"\s(até|ate|teto|max|máx)$", "", " ".join(partes[:-1]), flags=re.I)
    marca, nome = _separa_marca(resto)
    if not re.search(r"\w", nome):
        raise Erro(f"Em \"{linha}\" preciso de marca, modelo e teto. Exemplo: /add Omega 2561.80 7000")
    if not TETO_MIN <= teto <= TETO_MAX:
        raise Erro(f"O teto de \"{linha}\" ficou em R$ {fmt(teto)}. Use um valor entre "
                   f"R$ {fmt(TETO_MIN)} e R$ {fmt(TETO_MAX)}.")
    nome = nome[:60]
    ref = _ref(nome)
    if ref:
        limpa = re.sub(r"^(\d{4}\.\d{2})\.00$", r"\1", ref).upper()
        nome = nome.replace(ref, limpa)
    return marca, nome, teto


def fmt(n):
    return f"{n:,}".replace(",", ".")


# ───────────────────────── banco ─────────────────────────
def _chave(m):
    base = m["ref"] or m["nome"]
    return m["marca"], re.sub(r"[^a-z0-9]", "", base.lower())


def adicionar(marca, nome, teto, quem="", chat=""):
    """Grava. Mesmo modelo (ou mesma ref) de novo = muda o teto. Devolve (modelo, era_novo)."""
    ch = _chave({"marca": marca, "nome": nome, "ref": _ref(nome)})
    ja = next((m for m in _lista if _chave(m) == ch), None)
    if ja:
        _conn.execute("UPDATE modelos SET teto=?, quem=?, chat=?, pendente=1 WHERE id=?",
                      (teto, quem, chat, ja["id"]))
    else:
        _conn.execute("INSERT INTO modelos (marca, nome, teto, quem, chat) VALUES (?,?,?,?,?)",
                      (marca, nome, teto, quem, chat))
    _conn.commit()
    _carregar()
    return next(m for m in _lista if _chave(m) == ch), ja is None


def achar(txt):
    """Pelo número da lista, pela ref ou pelo nome (com ou sem a marca)."""
    txt = txt.strip()
    if re.fullmatch(r"\d{1,3}", txt):
        i = int(txt)
        return _lista[i - 1] if 1 <= i <= len(_lista) else None
    n = re.sub(r"[^a-z0-9]", "", txt.lower())
    if not n:
        return None
    for m in _lista:
        nome = re.sub(r"[^a-z0-9]", "", m["nome"].lower())
        marca = re.sub(r"[^a-z0-9]", "", m["marca"].lower())
        if n in (nome, marca + nome, _chave(m)[1], marca + _chave(m)[1]):
            return m
    return None


def remover(m):
    _conn.execute("DELETE FROM modelos WHERE id=?", (m["id"],))
    _conn.commit()
    _carregar()


def concluir(m):
    _conn.execute("UPDATE modelos SET pendente=0 WHERE id=? AND teto=?", (m["id"], m["teto"]))
    _conn.commit()
    _carregar()


# ───────────────────────── busca e filtro ─────────────────────────
def _jp(nome):
    n = nome.lower()
    for en, jp in sorted(NOMES_JP.items(), key=lambda x: -len(x[0])):
        n = re.sub(rf"(?<![a-z]){re.escape(en)}(?![a-z0-9])", jp, n)
    return n


def tem_nome_jp(m):
    return bool(m["ref"]) or _jp(m["nome"]) != m["nome"].lower()


def _keywords(marca, nome, ref):
    alvo = ref or nome
    jp = MARCAS.get(marca, (None, None))[1]
    ks = [f"{marca} {alvo}".lower()]
    if jp and jp.lower() != marca.lower():
        ks.append(f"{jp} {ref.lower() if ref else _jp(nome)}")
    elif not ref and _jp(nome) != nome.lower():
        ks.append(f"{marca} {_jp(nome)}".lower())
    return ks


def _rx(txt):
    """Aceita a ref com ponto, traço, espaço, colada e com .00 no fim."""
    pedacos = re.findall(r"[a-z]+|\d+|[^\W\d_a-z]+", normaliza(txt))
    corpo = r"[.\s\-/・]*".join(re.escape(p) for p in pedacos)
    ini = r"(?<![a-z0-9])" if re.match(r"[a-z0-9]", pedacos[0]) else ""
    fim = r"(?:[.\s\-]?00)?(?!\d)" if pedacos[-1].isdigit() else \
          r"(?![a-z])" if re.match(r"[a-z]", pedacos[-1]) else ""
    return ini + corpo + fim


def _termos(marca, nome, ref):
    if ref:
        # ref que termina em letra pode ter sufixo no anúncio (AL38 → AL38TA)
        return [re.compile(re.sub(r"\(\?!\[a-z\]\)$", "", _rx(ref)))]
    alts = {_rx(nome), _rx(_jp(nome))}
    return [re.compile("|".join(sorted(alts)))]


def _marca_no_titulo(marca, t):
    termos = MARCAS.get(marca, ([marca.lower()], None))[0]
    return any(re.search(rf"(?<![a-z0-9]){re.escape(x)}(?![a-z])", t) if x.isascii() else x in t
               for x in termos)


def casar(title):
    """Modelo da lista que bate com o título, ou None. Ref tem prioridade sobre nome."""
    t = normaliza(title)
    for m in sorted(_lista, key=lambda m: m["ref"] is None):
        if _marca_no_titulo(m["marca"], t) and any(r.search(t) for r in m["termos"]):
            return m
    return None


def avaliar(m, title, price_jpy, is_auction=False):
    """Retorna None (descartar) ou { ref, linha, preco_brl, teto, classificacao, marca }"""
    t = normaliza(title)
    if eh_acessorio(t) or any(x in t for x in FALSO + PECAS):
        return None
    # "2531.80用 ベゼル" = peça feita PARA o relógio
    if m["ref"] and re.search(_rx(m["ref"]) + r"\s?(?:他)?用(?!品)", t):
        return None
    # Com ref o tamanho já é o que ele pediu (2561.80 sai como "メンズ レディース").
    if not m["ref"] and any(x in t for x in FEMININO):
        return None
    brl = int((price_jpy or 0) * JPY_TO_BRL)
    if brl <= 0 or brl > m["teto"]:
        return None
    if not is_auction and price_jpy < 57142:      # piso R$ 2.000 só no preço fixo
        return None
    if any(x in t for x in JUNK):
        c = "JUNK"
    elif brl <= m["teto"] * 0.6:
        c = "PRIORIDADE"
    else:
        c = "ANALISAR"
    return {"ref": None, "linha": m["nome"], "preco_brl": brl, "teto": m["teto"],
            "classificacao": c, "marca": m["marca"]}


def teto_da_busca(keyword):
    """Teto em R$ se a keyword é de um modelo da lista, senão None."""
    ts = [m["teto"] for m in _lista if keyword in m["keywords"]]
    return max(ts) if ts else None


def eh_da_lista(marca, linha):
    return any(m["marca"] == marca and m["nome"] == linha for m in _lista)
