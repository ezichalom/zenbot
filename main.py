"""
ZenScrapperBot — v2 (API stream do ZenMarket)
==============================================
Substitui o scraping de HTML (Mercari + Yahoo Auctions) pela API interna
de busca do ZenMarket descoberta via engenharia reversa em 03/07/2026:

    POST https://zenmarket.jp/pt/search.aspx?stream=1  →  SSE (store-result)

Vantagens sobre a v1 (preservada em main_legacy.py):
  - JSON estruturado: título, preço, URL, imagem, vendedor — sem BeautifulSoup
  - Dados de leilão NATIVOS do Yahoo: Bids, BuyoutPrice, EndTime exato (+09:00)
    → aposenta o parse_yahoo_end_time() aproximado
  - 1 request cobre Mercari + Yahoo Auctions de uma vez
  - Menos requests/ciclo = menos risco de bloqueio

Toda a lógica de negócio da v1 foi mantida:
  SQLite (seen/auctions/price_history), tetos por marca, alerta de bom
  negócio (% abaixo da média), BAD_WORDS, tradução PT, alertas 24h/1h.
"""

import os
import asyncio
import logging
import re
import sqlite3
from datetime import datetime, timezone, timedelta
from functools import lru_cache
import time as _time

from telegram import Bot
from telegram.error import RetryAfter, TimedOut
from deep_translator import GoogleTranslator

from zenmarket_stream import search as zen_search, STORE
import grand_seiko as gs
import omega as om
import cartier as ct
import jaeger as jl
import panerai as pn
import tag as tg
import modelos as md
from acessorios import eh_acessorio, normaliza, classificar

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("zenbot")
# httpx loga a URL completa de cada chamada ao Telegram, que inclui o token.
logging.getLogger("httpx").setLevel(logging.WARNING)

# ─────────────────────────────────────────────
# ENV
# ─────────────────────────────────────────────
TOKEN   = os.getenv("TOKEN")
CHAT_ID = os.getenv("CHAT_ID")                      # grupo — Grand Seiko
# Bvlgari (Diagono + Aluminium) vão pra este chat (teu privado). Se não
# definido, cai no CHAT_ID (grupo) pra não perder alerta.
# AL38/AC38 (Aluminium clássico) vão pra este chat (privado). Todo o resto
# (outros Bvlgari + Grand Seiko) vai pro CHAT_ID (grupo).
CHAT_ID_PRIVADO = os.getenv("CHAT_ID_BVLGARI") or os.getenv("CHAT_ID_PRIVADO") or CHAT_ID
# Peças e originais (caixa, papéis, elos, peças de movimento): vão pra aba
# "Peças e acessórios" do painel. Se esta variável existir no Railway, também
# vão pra esse grupo do Telegram; sem ela, só painel.
CHAT_ID_PECAS = os.getenv("CHAT_ID_PECAS")

def _destino_bvlgari(title):
    """AL38 ou AC38 no título → privado. Qualquer outro Bvlgari → grupo."""
    # NFKC + junta "AL 38 A" / "AL-38" / "ＡＬ３８" → "al38" (antes esses iam pro grupo).
    t = re.sub(r"(?<![a-z0-9])(al|ac)[\s\-]*(38)", r"\1\2", normaliza(title))
    if "al38" in t or "ac38" in t:
        return CHAT_ID_PRIVADO
    return CHAT_ID

# Intervalo entre ciclos completos de busca (segundos).
# 300s = 5 min. Configurável via variável de ambiente no Railway.
POLL_INTERVAL = int(os.getenv("POLL_INTERVAL", "1200"))  # 20 min — reduz volume de alertas

# Heartbeat: a cada HEARTBEAT_HOURS o bot manda um "sinal de vida" no Telegram
# com um resumo (buscas OK, itens novos). Assim você sabe que está rodando —
# e recebe um ALERTA imediato se começar a falhar de forma persistente.
HEARTBEAT_HOURS = float(os.getenv("HEARTBEAT_HOURS", "6"))
_hb_stats = {"ok": 0, "novos": 0, "erros": 0, "last": 0.0, "alerted_down": False,
             "inicio": __import__("time").time(), "last_ok_ts": 0.0, "last_cycle_ts": 0.0}

bot = Bot(token=TOKEN)

# Botão "👎 Lixo" nos alertas: o anúncio que está sendo enviado fica aqui
# (contextvar), e safe_photo/safe_message anexam o botão sozinhos.
import contextvars, hashlib
_ALERTA_UID = contextvars.ContextVar("alerta_uid", default=None)


def _teclado_lixo(uid):
    from telegram import InlineKeyboardButton, InlineKeyboardMarkup
    h = hashlib.sha1(uid.encode()).hexdigest()[:12]
    try:
        cursor.execute("INSERT OR IGNORE INTO botoes (h, uid) VALUES (?, ?)", (h, uid))
        conn.commit()
    except Exception:
        return None
    return InlineKeyboardMarkup([[InlineKeyboardButton("👎 Lixo", callback_data=f"lx:{h}")]])


def _com_botao(kwargs):
    uid = _ALERTA_UID.get()
    if uid and "reply_markup" not in kwargs:
        kb = _teclado_lixo(uid)
        if kb:
            kwargs["reply_markup"] = kb
    return kwargs


async def safe_message(**kwargs):
    """Envia mensagem tratando flood control (espera e reenvia)."""
    kwargs = _com_botao(kwargs)
    for _ in range(3):
        try:
            return await bot.send_message(**kwargs)
        except RetryAfter as e:
            await asyncio.sleep(e.retry_after + 1)
        except TimedOut:
            await asyncio.sleep(3)
    # última tentativa sem capturar
    try:
        return await bot.send_message(**kwargs)
    except Exception as e:
        log.warning("Falha final ao enviar mensagem: %s", e)


def _baixar_foto(url):
    """Baixa a foto aqui no bot. Alguns CDNs (Yahoo, Mercari...) recusam o
    servidor do Telegram — aí ele responde "Failed to get http url content"."""
    import requests
    r = requests.get(url, timeout=15, headers={
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36",
        "Referer": "https://zenmarket.jp/"})
    r.raise_for_status()
    if len(r.content) < 500:
        raise ValueError("imagem vazia")
    return r.content


async def safe_photo(**kwargs):
    """Envia foto tratando flood control; se o Telegram não conseguir buscar a
    URL, baixa a imagem aqui e manda os bytes. Se ainda falhar, o chamador
    cai pra texto."""
    kwargs = _com_botao(kwargs)
    for _ in range(3):
        try:
            return await bot.send_photo(**kwargs)
        except RetryAfter as e:
            await asyncio.sleep(e.retry_after + 1)
        except TimedOut:
            await asyncio.sleep(3)
        except Exception as e:
            foto = kwargs.get("photo")
            if isinstance(foto, str) and ("url content" in str(e).lower()
                                          or "wrong type of the web page" in str(e).lower()
                                          or "wrong file identifier" in str(e).lower()):
                kwargs["photo"] = await asyncio.to_thread(_baixar_foto, foto)
                continue
            raise
    return await bot.send_photo(**kwargs)  # deixa estourar pro fallback texto

# ─────────────────────────────────────────────
# BANCO DE DADOS (idêntico à v1)
# ─────────────────────────────────────────────
# Banco em /data (Volume do Railway) se existir — sobrevive a redeploys,
# acabando com a "enxurrada" de re-alertas. Sem Volume, cai no local.
DB_DIR  = "/data" if os.path.isdir("/data") else "."
DB_PATH = os.path.join(DB_DIR, "seen.db")
conn   = sqlite3.connect(DB_PATH)
log.info("Banco de dados em: %s", DB_PATH)
cursor = conn.cursor()

cursor.execute("CREATE TABLE IF NOT EXISTS seen (id TEXT PRIMARY KEY)")
cursor.execute("CREATE TABLE IF NOT EXISTS seen_content (fp TEXT PRIMARY KEY)")
cursor.execute("CREATE TABLE IF NOT EXISTS sku_prices (uid TEXT PRIMARY KEY, price INTEGER)")
cursor.execute("""
    CREATE TABLE IF NOT EXISTS oportunidades (
        uid        TEXT PRIMARY KEY,
        marca      TEXT,
        ref        TEXT,
        titulo     TEXT,
        preco_brl  INTEGER,
        preco_jpy  INTEGER,
        tipo       TEXT,
        status     TEXT,
        venda      TEXT,
        foto       TEXT,
        url        TEXT,
        ts         TEXT
    )
""")
cursor.execute("""
    CREATE TABLE IF NOT EXISTS auctions (
        id        TEXT PRIMARY KEY,
        title     TEXT,
        price     INTEGER,
        end_time  TEXT,
        link      TEXT,
        alerted24 INTEGER DEFAULT 0,
        alerted1  INTEGER DEFAULT 0
    )
""")
cursor.execute("""
    CREATE TABLE IF NOT EXISTS watch_prices (
        sku        TEXT PRIMARY KEY,
        last_price INTEGER
    )
""")
cursor.execute("""
    CREATE TABLE IF NOT EXISTS price_history (
        keyword TEXT,
        price   INTEGER,
        source  TEXT,
        ts      TEXT
    )
""")
cursor.execute("CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT)")
# Colunas novas do painel (linha do relógio, teto de compra, fim do leilão).
# alertado: 1 = foi pro Telegram, 0 = só painel (semente silenciosa / peça sem
# grupo), NULL = anterior a essa coluna. titulo_orig: título original em japonês.
# preco_ant_jpy: preço antes da última queda (o alerta de queda também atualiza o painel).
cursor.execute("CREATE TABLE IF NOT EXISTS botoes (h TEXT PRIMARY KEY, uid TEXT)")
cursor.execute("""CREATE TABLE IF NOT EXISTS feedback (
    uid TEXT PRIMARY KEY, marca TEXT, titulo TEXT, titulo_orig TEXT, url TEXT,
    preco_brl INTEGER, status TEXT, quem TEXT, origem TEXT, ts TEXT)""")
conn.commit()
for _col, _tipo in (("linha", "TEXT"), ("teto_brl", "INTEGER"), ("fim", "TEXT"), ("categoria", "TEXT"),
                    ("alertado", "INTEGER"), ("titulo_orig", "TEXT"), ("preco_ant_jpy", "INTEGER")):
    try:
        cursor.execute(f"ALTER TABLE oportunidades ADD COLUMN {_col} {_tipo}")
    except sqlite3.OperationalError:
        pass   # já existe
cursor.execute("CREATE INDEX IF NOT EXISTS idx_price_history_kw ON price_history(keyword)")
# price_history crescia sem limite (cada leilão já visto gravava 1 linha por
# ciclo). Mantém só os últimos 90 dias.
cursor.execute("DELETE FROM price_history WHERE ts < ?",
               ((datetime.now(timezone.utc) - timedelta(days=90)).isoformat(),))
conn.commit()
md.iniciar(conn)     # modelos adicionados pelo Telegram (/add)

def meta_get(k):
    cursor.execute("SELECT v FROM meta WHERE k=?", (k,))
    row = cursor.fetchone()
    return row[0] if row else None

def meta_set(k, v):
    cursor.execute("INSERT OR REPLACE INTO meta VALUES (?,?)", (k, str(v)))
    conn.commit()

import hashlib as _hashlib

def content_fingerprint(title, price):
    """Impressão digital do anúncio para deduplicar o MESMO relógio
    anunciado em várias lojas (Rakuten/Rakuma/Mercari costumam repetir).

    - título normalizado: minúsculo, só letras/números (remove espaços,
      pontuação e quebras que variam entre plataformas)
    - preço arredondado pra faixa de ¥1.000 (pequenas diferenças de taxa
      entre lojas não quebram o match)
    """
    t = "".join(ch for ch in (title or "").lower() if ch.isalnum())
    faixa = (price or 0) // 1000
    base = f"{t}|{faixa}"
    return _hashlib.md5(base.encode("utf-8")).hexdigest()

def seen(i):
    cursor.execute("SELECT 1 FROM seen WHERE id=?", (i,))
    return cursor.fetchone()

def save(i):
    cursor.execute("INSERT OR IGNORE INTO seen VALUES (?)", (i,))
    conn.commit()

def seen_content_fp(fp):
    cursor.execute("SELECT 1 FROM seen_content WHERE fp=?", (fp,))
    return cursor.fetchone()

def save_content_fp(fp):
    cursor.execute("INSERT OR IGNORE INTO seen_content VALUES (?)", (fp,))
    conn.commit()

def get_sku_price(uid):
    cursor.execute("SELECT price FROM sku_prices WHERE uid=?", (uid,))
    row = cursor.fetchone()
    return row[0] if row else None

def set_sku_price(uid, price):
    cursor.execute("INSERT OR REPLACE INTO sku_prices VALUES (?,?)", (uid, price))
    conn.commit()

def save_price_history(keyword, price, source):
    cursor.execute(
        "INSERT INTO price_history VALUES (?,?,?,?)",
        (keyword, price, source, datetime.now(timezone.utc).isoformat())
    )
    conn.commit()

def get_avg_price(keyword):
    cursor.execute("SELECT AVG(price) FROM price_history WHERE keyword=?", (keyword,))
    row = cursor.fetchone()
    return row[0] if row and row[0] else None

def save_auction(id, title, price, end_time, link):
    cursor.execute("""
        INSERT OR IGNORE INTO auctions (id, title, price, end_time, link)
        VALUES (?,?,?,?,?)
    """, (id, title, price, end_time, link))
    conn.commit()

def get_active_auctions():
    cursor.execute("SELECT id, title, price, end_time, link, alerted24, alerted1 FROM auctions")
    return cursor.fetchall()

def mark_alerted(id, field):
    cursor.execute(f"UPDATE auctions SET {field}=1 WHERE id=?", (id,))
    conn.commit()

def update_auction_price(id, price):
    cursor.execute("UPDATE auctions SET price=? WHERE id=?", (price, id))
    conn.commit()

def remove_auction(id):
    cursor.execute("DELETE FROM auctions WHERE id=?", (id,))
    conn.commit()

# ─────────────────────────────────────────────
# CONFIGURAÇÕES (idênticas à v1)
# ─────────────────────────────────────────────
JPY_TO_BRL = 0.035

# Buffer circular de oportunidades exibidas na landing page.
OPS_LIMIT = int(os.getenv("OPS_LIMIT", "2000"))

def salvar_oportunidade(uid, marca, ref, titulo, preco_brl, preco_jpy,
                        tipo, status, venda, foto, url,
                        linha=None, teto_brl=None, fim=None, categoria="relogio",
                        alertado=True, titulo_orig=None):
    """Grava a oportunidade e mantém o buffer no limite (apaga as mais antigas)."""
    if linha is None:
        linha = linha_de(marca, titulo)
    if teto_brl is None:
        teto_brl = teto_de(marca, ref, linha)
    cursor.execute("""
        INSERT OR REPLACE INTO oportunidades
        (uid, marca, ref, titulo, preco_brl, preco_jpy, tipo, status, venda, foto, url, ts,
         linha, teto_brl, fim, categoria, alertado, titulo_orig)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
    """, (uid, marca, ref, titulo, preco_brl, preco_jpy, tipo, status, venda, foto, url,
          datetime.now(timezone.utc).isoformat(), linha, teto_brl, fim, categoria,
          1 if alertado else 0, titulo_orig))
    # Buffer circular: passou do limite, sai primeiro peça, depois relógio
    # (sempre o mais antigo de cada grupo).
    cursor.execute("""
        DELETE FROM oportunidades WHERE uid NOT IN (
            SELECT uid FROM oportunidades
            ORDER BY CASE WHEN categoria='peca' THEN 1 ELSE 0 END, ts DESC LIMIT ?
        )
    """, (OPS_LIMIT,))
    conn.commit()

def listar_oportunidades():
    """Lista pro painel. Leilão ainda ativo traz o lance atual (tabela auctions)."""
    cursor.execute("""
        SELECT o.uid, o.marca, o.ref, o.titulo, o.preco_brl, o.preco_jpy, o.tipo, o.status,
               o.venda, o.foto, o.url, o.ts, o.linha, o.teto_brl,
               COALESCE(o.fim, a.end_time), a.price, COALESCE(o.categoria, 'relogio'),
               o.alertado, o.preco_ant_jpy
        FROM oportunidades o LEFT JOIN auctions a ON a.id = o.uid
        ORDER BY o.ts DESC
    """)
    cols = ["uid","marca","ref","titulo","preco_brl","preco_jpy","tipo","status","venda",
            "foto","url","ts","linha","teto_brl","fim","lance_jpy","categoria",
            "alertado","preco_ant_jpy"]
    out = []
    for row in cursor.fetchall():
        d = dict(zip(cols, row))
        d["da_lista"] = md.eh_da_lista(d["marca"], d["linha"])
        # Linha Cartier pausada fica no banco, mas não aparece no painel.
        if d["marca"] == "Cartier" and d["linha"] and d["linha"] not in ct.CARTIER_LINHAS_ATIVAS and not d["da_lista"]:
            continue
        # Grand Seiko desligado: some do painel (fica no banco, volta se religar).
        if d["marca"] == "Grand Seiko" and not GS_ATIVO and not d["da_lista"]:
            continue
        d["loja"] = d["uid"].split(":", 1)[0]
        d["lance_brl"] = int(d["lance_jpy"] * JPY_TO_BRL) if d["lance_jpy"] else None
        d["preco_ant_brl"] = int(d["preco_ant_jpy"] * JPY_TO_BRL) if d["preco_ant_jpy"] else None
        out.append(d)
    return out


# Faxina do painel (roda no início e a cada ciclo). Dias ajustáveis no Railway.
PAINEL_DIAS_RELOGIO  = int(os.getenv("PAINEL_DIAS_RELOGIO", "30"))   # relógio sai depois de 30 dias
PAINEL_DIAS_PECA     = int(os.getenv("PAINEL_DIAS_PECA", "7"))       # peça sai depois de 7 dias
PAINEL_DIAS_ENCERRADO = int(os.getenv("PAINEL_DIAS_ENCERRADO", "2")) # leilão sai 2 dias após fechar


def _dt(txt):
    try:
        d = datetime.fromisoformat(txt)
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except Exception:
        return None


def marcar_lixo(uid, quem, origem):
    """👎 Lixo: guarda o anúncio em 'feedback' (para afinar os filtros) e tira
    do painel e do monitor de leilões. Continua 'visto', então não volta."""
    row = cursor.execute("""SELECT marca, titulo, titulo_orig, url, preco_brl, status
                            FROM oportunidades WHERE uid=?""", (uid,)).fetchone()
    if row is None:
        a = cursor.execute("SELECT title, link, price FROM auctions WHERE id=?", (uid,)).fetchone()
        row = (None, a[0], a[0], a[1], int(a[2] * JPY_TO_BRL) if a[2] else None, None) if a else \
              (None, None, None, None, None, None)
    cursor.execute("""INSERT OR REPLACE INTO feedback
        (uid, marca, titulo, titulo_orig, url, preco_brl, status, quem, origem, ts)
        VALUES (?,?,?,?,?,?,?,?,?,?)""",
        (uid, *row, quem, origem, datetime.now(timezone.utc).isoformat()))
    cursor.execute("DELETE FROM oportunidades WHERE uid=?", (uid,))
    cursor.execute("DELETE FROM auctions WHERE id=?", (uid,))
    conn.commit()
    log.info("👎 Lixo (%s, %s): %s — %s", origem, quem, uid, (row[2] or row[1] or "")[:60])


# ── Modelos pelo Telegram: /add, /modelos, /remover (ver modelos.py) ──
_MODELO_NOVO = asyncio.Event()     # acorda o search_loop pra buscar na hora


def _lista_modelos_txt():
    ms = md.listar()
    if not ms:
        return "Nenhum modelo na lista ainda.\n\n" + md.AJUDA
    return ("📋 Modelos adicionados por aqui:\n\n"
            + "\n".join(f"{i}. {m['marca']} {m['nome']} — até R$ {md.fmt(m['teto'])}"
                        for i, m in enumerate(ms, 1))
            + "\n\n/remover e o número tira da lista.")


def tirar_modelo(m):
    """Sai da busca, dos avisos e do painel. O 'seen' fica."""
    cursor.execute("SELECT id, title FROM auctions")
    leiloes = [(i,) for i, t in cursor.fetchall() if (md.casar(t) or {}).get("id") == m["id"]]
    cursor.executemany("DELETE FROM auctions WHERE id=?", leiloes)
    cursor.execute("DELETE FROM oportunidades WHERE marca=? AND linha=?", (m["marca"], m["nome"]))
    conn.commit()
    md.remover(m)


async def tratar_comando(msg):
    """Só responde no grupo e no privado já configurados no Railway."""
    chat = str(msg.chat_id)
    if chat not in {str(CHAT_ID), str(CHAT_ID_PRIVADO)}:
        return
    cmd, _, resto = msg.text.strip().replace("\n", " \n", 1).partition(" ")
    cmd, resto = cmd.split("@")[0].lower(), resto.strip()
    quem = (msg.from_user.first_name if msg.from_user else None) or "Telegram"

    if cmd in ("/add", "/adicionar"):
        linhas = [x.strip() for x in resto.splitlines() if x.strip()]
        if not linhas:
            await safe_message(chat_id=chat, text=md.AJUDA)
            return
        out, algum = [], False
        for x in linhas[:20]:
            try:
                m, novo = md.adicionar(*md.interpretar(re.sub(r"^/add(?:@\w+)?\s+", "", x)), quem=quem, chat=chat)
            except md.Erro as e:
                out.append(f"❌ {e}")
                continue
            algum = True
            out.append(f"✅ {m['marca']} {m['nome']} — até R$ {md.fmt(m['teto'])}"
                       + ("" if novo else " (teto atualizado)"))
            if not md.tem_nome_jp(m):
                out.append("   ⚠️ Não sei esse nome em japonês, então pode escapar anúncio. "
                           "Com a referência fica melhor.")
        if algum:
            out.append("\nVou buscar agora e já te digo o que está à venda.")
            _MODELO_NOVO.set()
        await safe_message(chat_id=chat, text="\n".join(out))
    elif cmd in ("/modelos", "/lista"):
        await safe_message(chat_id=chat, text=_lista_modelos_txt())
    elif cmd in ("/remover", "/remove"):
        m = md.achar(resto)
        if not m:
            await safe_message(chat_id=chat, text="Não achei esse modelo.\n\n" + _lista_modelos_txt())
            return
        tirar_modelo(m)
        await safe_message(chat_id=chat, text=f"🗑 {m['marca']} {m['nome']} saiu da busca, dos avisos e do painel.")
    elif cmd in ("/ajuda", "/help", "/start"):
        await safe_message(chat_id=chat, text=md.AJUDA)


async def registrar_comandos():
    """Faz os comandos aparecerem no menu "/" do Telegram."""
    from telegram import BotCommand
    try:
        await bot.set_my_commands([
            BotCommand("add", "Adicionar modelo: marca, modelo e teto"),
            BotCommand("modelos", "Ver os modelos adicionados"),
            BotCommand("remover", "Tirar um modelo da lista"),
            BotCommand("ajuda", "Como usar")])
    except Exception as e:
        log.warning("Não consegui registrar o menu de comandos: %s", e)


async def escutar_botoes():
    """Recebe os toques no botão 👎 Lixo do Telegram (long polling)."""
    from telegram import InlineKeyboardButton, InlineKeyboardMarkup
    offset = int(meta_get("tg_offset") or 0) or None
    await registrar_comandos()
    webhook_limpo = False
    while True:
        try:
            ups = await bot.get_updates(offset=offset, timeout=25, read_timeout=40,
                                        allowed_updates=["callback_query", "message"])
        except Exception as e:
            txt = str(e).lower()
            if "webhook" in txt and not webhook_limpo:
                await bot.delete_webhook()
                webhook_limpo = True
                continue
            log.warning("Botões: falha no get_updates (%s); tento de novo em 30s.", e)
            await asyncio.sleep(30)
            continue
        for u in ups:
            offset = u.update_id + 1
            meta_set("tg_offset", str(offset))
            if u.message and (u.message.text or "").startswith("/"):
                try:
                    await tratar_comando(u.message)
                except Exception as e:
                    log.warning("Comando do Telegram falhou (%s).", e)
                continue
            q = u.callback_query
            if not q or not (q.data or "").startswith("lx:"):
                continue
            try:
                if q.data == "lx:ok":
                    await q.answer("Já marcado como lixo.")
                    continue
                r = cursor.execute("SELECT uid FROM botoes WHERE h=?", (q.data[3:],)).fetchone()
                if not r:
                    await q.answer("Não achei esse anúncio.")
                    continue
                quem = (q.from_user.first_name if q.from_user else None) or "Telegram"
                marcar_lixo(r[0], quem, "telegram")
                await q.answer("Anotado como lixo. Saiu do painel.")
                await q.edit_message_reply_markup(InlineKeyboardMarkup(
                    [[InlineKeyboardButton(f"🗑 Lixo — {quem}", callback_data="lx:ok")]]))
            except Exception as e:
                log.warning("Botões: falha ao tratar toque (%s).", e)


def ajustes_1612():
    """Uma vez: leilão PRIORIDADE por lance inicial vira ACOMPANHAR; peças
    desligadas saem do painel; reclassifica relógios com o filtro novo."""
    if meta_get("ajustes_1612"):
        return
    cursor.execute("""UPDATE oportunidades SET status='ACOMPANHAR' WHERE tipo='Leilão'
                      AND status='PRIORIDADE' AND teto_brl > 0 AND preco_brl < ? * teto_brl""",
                   (LANCE_BAIXO_PCT,))
    n_ac = cursor.rowcount
    n_pc = 0
    if not PECAS_ATIVO:
        cursor.execute("DELETE FROM oportunidades WHERE categoria='peca'")
        n_pc = cursor.rowcount
    cursor.execute("SELECT uid, COALESCE(titulo_orig, titulo) FROM oportunidades")
    fora = [u for u, t in cursor.fetchall() if classificar(t)[0] != "relogio"]
    cursor.executemany("DELETE FROM oportunidades WHERE uid=?", [(u,) for u in fora])
    cursor.executemany("DELETE FROM auctions WHERE id=?", [(u,) for u in fora])
    conn.commit()
    meta_set("ajustes_1612", "1")
    log.info("Ajustes 16/12: %s leilões → ACOMPANHAR, %s peças e %s não-relógios fora do painel.",
             n_ac, n_pc, len(fora))


LIMPEZA_PANERAI = "2"

def limpar_panerai():
    """Tira do painel o que o filtro ATUAL da Panerai não considera relógio.
    Roda uma vez por versão (mude LIMPEZA_PANERAI ao mexer no filtro)."""
    if meta_get("limpeza_panerai") == LIMPEZA_PANERAI:
        return
    cursor.execute("SELECT uid, COALESCE(titulo_orig, titulo) FROM oportunidades WHERE marca='Panerai'")
    fora = [(u,) for u, t in cursor.fetchall() if not pn._eh_relogio(t, normaliza(t))]
    cursor.executemany("DELETE FROM oportunidades WHERE uid=?", fora)
    cursor.executemany("DELETE FROM auctions WHERE id=?", fora)
    conn.commit()
    meta_set("limpeza_panerai", LIMPEZA_PANERAI)
    log.info("Panerai: %s anúncios que não eram relógio saíram do painel.", len(fora))


def limpar_antigos(compactar=False):
    """Apaga do painel o que já ficou velho e os leilões que já acabaram.
    O 'seen' (anúncios já vistos) NÃO é apagado: assim nada volta a alertar."""
    agora = datetime.now(timezone.utc)
    corte_rel = (agora - timedelta(days=PAINEL_DIAS_RELOGIO)).isoformat()
    corte_pec = (agora - timedelta(days=PAINEL_DIAS_PECA)).isoformat()
    cursor.execute("DELETE FROM oportunidades WHERE COALESCE(categoria,'relogio')!='peca' AND ts < ?", (corte_rel,))
    n_rel = cursor.rowcount
    cursor.execute("DELETE FROM oportunidades WHERE categoria='peca' AND ts < ?", (corte_pec,))
    n_pec = cursor.rowcount
    limite_enc = agora - timedelta(days=PAINEL_DIAS_ENCERRADO)
    cursor.execute("""SELECT o.uid, COALESCE(o.fim, a.end_time) FROM oportunidades o
                      LEFT JOIN auctions a ON a.id = o.uid WHERE COALESCE(o.fim, a.end_time) IS NOT NULL""")
    enc = [u for u, f in cursor.fetchall() if (_dt(f) or agora) < limite_enc]
    cursor.executemany("DELETE FROM oportunidades WHERE uid=?", [(u,) for u in enc])
    cursor.execute("SELECT id, end_time FROM auctions")
    acabou = [i for i, f in cursor.fetchall() if (_dt(f) or agora) < agora - timedelta(days=1)]
    cursor.executemany("DELETE FROM auctions WHERE id=?", [(i,) for i in acabou])
    conn.commit()
    if n_rel or n_pec or enc or acabou:
        log.info("Faxina do painel: %s relógios > %sd, %s peças > %sd, %s leilões encerrados; %s leilões fora do monitor.",
                 n_rel, PAINEL_DIAS_RELOGIO, n_pec, PAINEL_DIAS_PECA, len(enc), len(acabou))
    if compactar:
        conn.execute("VACUUM")


def atualizar_preco_painel(uid, novo_jpy, antigo_jpy=None):
    """Preço fixo mudou: o painel passa a mostrar o preço atual (antes ficava
    o da 1ª vez, e não batia com o alerta de queda do Telegram)."""
    if antigo_jpy is not None and novo_jpy < antigo_jpy:
        cursor.execute("""UPDATE oportunidades SET preco_jpy=?, preco_brl=?,
                          preco_ant_jpy=COALESCE(preco_ant_jpy, ?) WHERE uid=?""",
                       (novo_jpy, int(novo_jpy * JPY_TO_BRL), antigo_jpy, uid))
    else:
        cursor.execute("UPDATE oportunidades SET preco_jpy=?, preco_brl=? WHERE uid=?",
                       (novo_jpy, int(novo_jpy * JPY_TO_BRL), uid))
    conn.commit()


# Linha e teto de compra (R$) de cada anúncio — mostrados no painel.
_LINHAS = [
    ("Omega",   ("aqua terra", "aquaterra", "アクアテラ"),               "Aqua Terra"),
    ("Omega",   ("speedmaster", "speed master", "スピードマスター", "スピマス"), "Speedmaster"),
    ("Omega",   ("seamaster", "シーマスター"),                           "Seamaster"),
    ("Cartier", ("roadster", "ロードスター"),                            "Roadster"),
    ("Cartier", ("panth", "パンテール", "pantera"),                      "Panthère"),
    ("Cartier", ("chronoscaph", "クロノスカフ", "must 21", "マスト21"),   "Chronoscaph 21"),
    ("Cartier", ("tank", "タンク"),                                      "Tank"),
    ("Cartier", ("ronde", "ロンド"),                                     "Ronde"),
    ("Tag Heuer", ("senna", "セナ", "cg11"),                             "S/el Senna"),
    ("Tag Heuer", ("aquaracer", "aqua racer", "アクアレーサー"),        "Aquaracer"),
    ("Bvlgari", ("aluminium", "alumínio", "aluminio", "アルミニウム",
                 "al38", "al44", "ac38"),                               "Aluminium"),
    ("Bvlgari", ("diagono", "ディアゴノ", "scuba", "スクーバ",
                 "lcv", "sd38", "sd40", "ch35", "ch40"),                 "Diagono"),
    ("Bvlgari", ("bb33", "bb38", "solotempo", "ソロテンポ"),              "Bvlgari Bvlgari"),
] + [("Jaeger-LeCoultre", termos, nome) for termos, nome in jl._LINHAS] \
  + [("Panerai", termos, nome) for termos, nome in pn._LINHAS]

def linha_de(marca, titulo):
    t = normaliza(titulo)
    for m, termos, nome in _LINHAS:
        if m == marca and any(x in t for x in termos):
            return nome
    if marca in ("Jaeger-LeCoultre", "Panerai"):
        return "Outros"
    return "Grand Seiko" if marca == "Grand Seiko" else None

def teto_de(marca, ref, linha):
    if marca == "Omega":
        if ref and ref.replace(".", "") in om.OMEGA_REF_MAX_BRL:
            return om.OMEGA_REF_MAX_BRL[ref.replace(".", "")]
        return {"Speedmaster": om.OMEGA_GEN_SPEED_BRL, "Seamaster": om.OMEGA_GEN_SEA_BRL,
                "Aqua Terra": om.OMEGA_GEN_AQUA_BRL}.get(linha)
    if marca == "Cartier":
        return ct._TETOS.get(linha, ct.CARTIER_MAX_COMPRA_BRL)
    if marca == "Bvlgari":
        return BRAND_MAX_PRICE_BRL["bvlgari"]
    if marca == "Grand Seiko":
        return gs.GS_REF_MAX_BRL.get((ref or "").lower(), gs.GS_CATCHALL_BRL)
    if marca == "Jaeger-LeCoultre":
        return jl.JLC_TETOS_BRL.get(linha, jl.JLC_MAX_COMPRA_BRL)
    if marca == "Tag Heuer":
        return tg.TAG_TETOS_BRL.get(linha, tg.TAG_MAX_COMPRA_BRL)
    if marca == "Panerai":
        return pn.PANERAI_TETOS_BRL.get(linha, pn.PANERAI_MAX_COMPRA_BRL)
    return None


LIMPEZA_VERSAO = "classificacao-v1"

def limpar_lixo_painel():
    """Tira do painel o que o filtro ATUAL considera acessório/peça/livro
    (entrou antes da correção). Roda uma vez por versão do filtro."""
    if meta_get("limpeza_painel") == LIMPEZA_VERSAO:
        return
    cursor.execute("SELECT uid, titulo FROM oportunidades")
    lixo, pecas = [], []
    for uid, tit in cursor.fetchall():
        cat, _ = classificar(tit or "")
        (lixo if cat == "lixo" else pecas if cat == "peca" else []).append(uid)
    cursor.executemany("DELETE FROM oportunidades WHERE uid=?", [(u,) for u in lixo])
    cursor.executemany("UPDATE oportunidades SET categoria='peca', status='PECA' WHERE uid=?",
                       [(u,) for u in pecas])
    cursor.executemany("DELETE FROM auctions WHERE id=?", [(u,) for u in lixo + pecas])
    log.info("Painel: %s viraram 'peças e acessórios'.", len(pecas))
    # Omega de linha desligada (hoje só Speedmaster fica)
    _ficam = list(om.OMEGA_LINHAS_ATIVAS) + [m["nome"] for m in md.listar()]
    cursor.execute("""DELETE FROM oportunidades WHERE marca='Omega'
                      AND linha IS NOT NULL AND linha NOT IN ({})""".format(
                      ",".join("?" * len(_ficam))), _ficam)
    fora_linha = cursor.rowcount
    # e para de avisar "leilão encerrando" dessas linhas
    cursor.execute("SELECT id, title FROM auctions")
    sai = [i for i, tit in cursor.fetchall()
           if not md.casar(tit) and om.is_omega(normaliza(tit)) and om._linha_por_texto(normaliza(tit))[0] not in om.OMEGA_LINHAS_ATIVAS
           and not om._linha(om._detect_ref(normaliza(tit))) in om.OMEGA_LINHAS_ATIVAS]
    if not CARTIER_ATIVO:
        cursor.execute("SELECT id, title FROM auctions")
        sai += [i for i, tit in cursor.fetchall() if ct.is_cartier(normaliza(tit))]
    cursor.executemany("DELETE FROM auctions WHERE id=?", [(i,) for i in sai])
    conn.commit()
    log.info("Painel: %s Omega fora das linhas ativas removidos; %s leilões deixam de ser monitorados.",
             fora_linha, len(sai))
    meta_set("limpeza_painel", LIMPEZA_VERSAO)
    log.info("Painel: %s anúncios antigos removidos pelo filtro atual (%s).", len(lixo), LIMPEZA_VERSAO)


def marcar_keywords_existentes():
    """Keywords que já rodavam antes da semente por keyword não precisam
    de passada silenciosa. Roda uma vez."""
    if meta_get("kw_seed_init"):
        return
    agora = datetime.now(timezone.utc).isoformat()
    for k in _KW_ANTIGAS:
        if meta_get("kw:" + k) is None:
            meta_set("kw:" + k, agora)
    meta_set("kw_seed_init", agora)


def preencher_campos_painel():
    """Completa linha/teto/fim nas oportunidades antigas (roda 1x ao subir)."""
    cursor.execute("SELECT uid, marca, ref, titulo FROM oportunidades WHERE teto_brl IS NULL OR linha IS NULL")
    linhas = cursor.fetchall()
    for uid, marca, ref, titulo in linhas:
        lin = linha_de(marca, titulo)
        cursor.execute("UPDATE oportunidades SET linha=COALESCE(linha, ?), teto_brl=COALESCE(teto_brl, ?) WHERE uid=?",
                       (lin, teto_de(marca, ref, lin), uid))
    cursor.execute("""UPDATE oportunidades SET fim=(SELECT end_time FROM auctions a WHERE a.id=oportunidades.uid)
                      WHERE fim IS NULL AND tipo='Leilão'""")
    conn.commit()
    if linhas:
        log.info("Painel: %s oportunidades antigas ganharam linha/teto.", len(linhas))

# Tetos definidos em REAIS (R$) e convertidos para ienes automaticamente.
# Para ajustar no futuro: mude só o valor em R$ aqui embaixo.
BRAND_MAX_PRICE_BRL = {
    # "tag heuer":   3_950,   # DESATIVADO
    # "タグホイヤー": 3_950,   # DESATIVADO
    "bvlgari":     4_200,   # 20/12/2026: era 4_000
    "ブルガリ":    4_200,
    "omega":       8_000,
    "オメガ":      8_000,
    "speedmaster": 8_000,
}
BRAND_MAX_PRICE = {b: int(v / JPY_TO_BRL) for b, v in BRAND_MAX_PRICE_BRL.items()}

LANCE_BAIXO_PCT = float(os.getenv("LANCE_BAIXO_PCT", "0.4"))  # leilão com lance < 40% do teto = ACOMPANHAR
GOOD_DEAL_THRESHOLD = 0.20   # 20% abaixo da média histórica

KEYWORDS = [
    # Tag Heuer — DESATIVADO a pedido do Ezi (remova os # para reativar)
    # "タグホイヤー フォーミュラ1","tag heuer formula 1",
    # "tag heuer waz","tag heuer caz","waz1112","waz1110","caz1010",
    # Bvlgari — buscas AMPLAS (trazem todos os LCV/SD/CH/AL/BB nos resultados).
    # As referências específicas filtram via MUST_HAVE. Vão pro privado.
    "bvlgari diagono","bvlgari aluminium",
    "ブルガリ ディアゴノ","ブルガリ アルミニウム",
    # 15/12/2026: SD38S (Diagono Scuba) com busca própria — antes só aparecia
    # se viesse no meio da busca ampla. Teto = o do Bvlgari (BRAND_MAX_PRICE_BRL). Vai pro grupo.
    "bvlgari sd38s","ブルガリ sd38s","ブルガリ ディアゴノ スクーバ",
    # 20/12/2026: AL38 / AC38 com busca própria. Nas buscas amplas eles ficavam
    # soterrados por AL32/AL29/peças (50 por página, ordem por relevância) e
    # passavam batido — ex.: BookOff "AL 38 A 自動巻" (e1247945857).
    # "アルミニウム 自動巻" pega título com ref escrita com espaço/sem ref (AL38 é automático).
    "bvlgari al38","ブルガリ al38","ブルガリ アルミニウム 自動巻",
    "bvlgari ac38","ブルガリ ac38","ブルガリ アルミニウム クロノ",
    # Omega — DESATIVADO a pedido do Ezi (remova os # para reativar)
    # "omega","オメガ","speedmaster","3513",
]

# Buscas que alertam no Telegram JÁ na 1ª passada (sem "semente" silenciosa
# só pro painel). Pra modelos-alvo com pouco volume, o que já está à venda
# também é oportunidade — o filtro de preço/ref continua valendo.
KW_SEM_SEMENTE = {
    "bvlgari al38","ブルガリ al38","ブルガリ アルミニウム 自動巻",
    "bvlgari ac38","ブルガリ ac38","ブルガリ アルミニウム クロノ",
}

# Categorias com módulo próprio. Liga/desliga aqui.
# 07/12/2026: Grand Seiko religado, Cartier pausado, Jaeger-LeCoultre novo.
# 09/12/2026: Cartier volta só com Roadster (até R$ 13.000).
GS_ATIVO      = False   # 20/12/2026: desligado a pedido do Ezi (True religa)
OMEGA_ATIVO   = True
CARTIER_ATIVO = True    # linhas ligadas: ver cartier.CARTIER_LINHAS_ATIVAS
JLC_ATIVO     = True
# 16/12/2026: Tag Heuer S/el Senna (até R$ 6.000) e Cartier Tank/Ronde/Panthère.
# 21/12/2026: Tag Heuer Aquaracer geração antiga (até R$ 4.500), sem a nova (WBP).
TAG_ATIVO     = True
# 21/12/2026: Panerai, qualquer modelo até R$ 14.000 (preço do anúncio).
PANERAI_ATIVO = True
# 16/12/2026: peças desligadas a pedido do Ezi (elo, pulseira, coroa, caixa,
# papéis são descartados). True volta a mandar pra aba Peças / CHAT_ID_PECAS.
PECAS_ATIVO   = False

# Keywords que já rodavam antes da "semente por keyword" existir: não
# precisam de varredura silenciosa (ver marcar_keywords_existentes).
_KW_ANTIGAS = list(KEYWORDS) + list(om.OMEGA_KEYWORDS)

if GS_ATIVO:      KEYWORDS += gs.GS_KEYWORDS
if OMEGA_ATIVO:   KEYWORDS += om.OMEGA_KEYWORDS
if CARTIER_ATIVO: KEYWORDS += ct.CARTIER_KEYWORDS
if JLC_ATIVO:     KEYWORDS += jl.JLC_KEYWORDS
if TAG_ATIVO:     KEYWORDS += tg.TAG_KEYWORDS
if PANERAI_ATIVO: KEYWORDS += pn.PANERAI_KEYWORDS

BAD_WORDS = [
    # (comparado por token_in: "ring" não casa mais dentro de "string" etc.)
    "parts","部品","box only","case only","empty","箱のみ","ケースのみ",
    "manual","冊子","のみ",
    "pen","seed","book","reading",
    "pokemon","yugioh","toy","figure",
    "ムーブメント","movement","リューズ",
    # tamanhos femininos / boys que o Ezi não trabalha
    "al29","al32","dg29","lcv29","bb23","bb26",
    # Relógios femininos / boys (títulos originais em japonês — "feminino"
    # só aparece depois da tradução, por isso bloqueamos os termos de origem):
    "レディース","レディス","ladies","lady's","ladys","女性用","婦人",
    "ボーイズ","boys",
    # Não-relógios / linhas indesejadas que colavam pela marca:
    "óculos","oculos","sunglass","sunglasses","メガネ","眼鏡","サングラス",
    "conectado","connected","スマートウォッチ","smartwatch",
    "strass","ネックレス","necklace","指輪","ring","earring","ピアス","イヤリング",
    "bag","バッグ","財布","wallet","香水","perfume","キーホルダー",   # tamanhos Bvlgari que o Ezi não trabalha (feminino/boys)
    # Omega REATIVADO como categoria própria (ver omega.py) — não bloquear.
]

# Lojas monitoradas via API stream
# Todas as lojas disponíveis (IDs descobertos na engenharia reversa).
# Para parar de monitorar alguma, comente a linha correspondente.
MONITORED_STORES = [
    STORE["Rakuten"],       # 0
    STORE["YahooShopping"], # 18
    STORE["Rakuma"],        # 25
    STORE["ZenPlus"],       # 26
    STORE["Mercari"],       # 27
    STORE["YahooAuction"],  # 28
    STORE["SnkrDunk"],      # 53
    STORE["Ragtag"],        # 57
    STORE["BrandOff"],      # 63
]

# ─────────────────────────────────────────────
# UTILITÁRIOS
# ─────────────────────────────────────────────
def convert(p):
    if not p:
        return "N/A"
    return f"¥{p:,}  (~R$ {int(p * JPY_TO_BRL):,})"

@lru_cache(maxsize=4000)
def translate(t):
    try:
        return GoogleTranslator(source="auto", target="pt").translate(t)
    except Exception:
        return t

# Referência no título já identifica a marca — assim o teto se aplica
# mesmo quando o vendedor não escreve o nome da marca (ex.: "CAZ1010 クロノ").
BRAND_PATTERNS = {
    # "tag heuer": ["タグホイヤー","waz","caz","formula","フォーミュラ"],   # DESATIVADO
    "bvlgari":   ["ブルガリ","al38","al44","ac38","aluminium","アルミニウム",
                  "lcv35","lcv38","sd38","sd40","ch35","ch40","bb33","bb38",
                  "diagono","ディアゴノ"],
}

def get_brand(title):
    for brand, tokens in BRAND_PATTERNS.items():
        if token_in(title, tokens):
            return brand
    return None

def is_above_max_price(title, price):
    brand = get_brand(title)
    return bool(brand and price > BRAND_MAX_PRICE[brand])

def good_deal_flags(keyword, price):
    """Retorna (is_below_avg, is_below_max, pct_below_avg)"""
    avg = get_avg_price(keyword)
    is_below_avg = False
    pct = 0.0
    if avg and avg > 0:
        pct = (avg - price) / avg
        is_below_avg = pct >= GOOD_DEAL_THRESHOLD

    is_below_max = False
    for brand, max_p in BRAND_MAX_PRICE.items():
        if brand in keyword.lower():
            is_below_max = price < max_p
            break

    return is_below_avg, is_below_max, pct

# O título PRECISA conter pelo menos um destes termos (marca ou referência
# do radar do Ezi). Substitui o antigo filtro de "palavra de relógio", que
# barrava Tags legítimos (títulos japoneses sem 時計) e deixava passar
# relógio aleatório de outras marcas.

import re as _re

def _token_regex(tok):
    """Casa token respeitando fronteiras: nada de letra/número latino antes;
    se o token termina em dígito, nada de dígito depois (letras OK: AL38TA)."""
    esc = _re.escape(tok.lower())
    prefix = r"(?<![a-z0-9])"
    suffix = r"(?![0-9])" if tok[-1].isdigit() else ""
    return _re.compile(prefix + esc + suffix)

_MATCH_CACHE = {}

def token_in(text, tokens):
    t = text.lower()
    for tok in tokens:
        rx = _MATCH_CACHE.get(tok)
        if rx is None:
            rx = _MATCH_CACHE[tok] = _token_regex(tok)
        if rx.search(t):
            return True
    return False

MUST_HAVE = [
    # Tag Heuer — DESATIVADO a pedido do Ezi (remova os # para reativar)
    # "waz","caz","formula 1","formula1","フォーミュラ",
    # Bvlgari — referências monitoradas (filtram o que as buscas amplas trazem)
    # Aluminium
    "al38","al38g","al38ta","al44ta","al44a","ac38","aluminium","アルミニウム",
    # Diagono (LCV / SD / CH)
    "lcv35s","lcv35sg","lcv38s","lcv38sg","lcv35","lcv38",
    "sd38","sd38s","sd38sg","sd40s","sd40sg","sd40",
    "ch35s","ch35sg","ch40s","ch40sg","ch35","ch40",
    "diagono","ディアゴノ",
    # BB / Solotempo
    "bb33ss","bb38ss","bb33","bb38",
]

# (STRAP_WORDS removida — ver acessorios.py) 

# (STRAP_HARD removida — ver acessorios.py) 

# (WATCH_SIGNAL removida — ver acessorios.py) 

_REF_ESPACO = _re.compile(r"(?<![a-z0-9])(al|ac|sd|lcv|ch|bb|dg|scb)\s+(\d{2})")

def valid(title, description, price, is_auction=False):
    """Filtro de qualidade: bloqueios + termo do radar + faixa de preço."""
    # NFKC + minúsculo, e junta ref com espaço ("AL 32 TA" → "al32 ta"),
    # senão o "al32" (feminino) não era pego e o "al38" com espaço não casava.
    t = _REF_ESPACO.sub(r"\1\2", normaliza(title))

    if token_in(t, BAD_WORDS):
        return False
    # Pulseira/elo/caixa avulsos, "compatível com", livro etc.
    # (regra compartilhada em acessorios.py — relógio completo com
    #  "純正ブレス"/"ラバーベルト" no título passa normalmente)
    if eh_acessorio(t):
        return False
    if not token_in(t, MUST_HAVE):
        return False
    if not price:
        return False
    if not is_auction and price < 57142:
        return False
    if is_above_max_price(title, price):
        return False
    return True

def build_link(product):
    """Converte o produto para o link de compra dentro do ZenMarket."""
    sku = product["sku"]
    if product["storeName"] == "Mercari":
        return f"https://zenmarket.jp/pt/mercariProduct.aspx?itemCode={sku}"
    if product["storeName"] == "YahooAuction":
        return f"https://zenmarket.jp/pt/auction.aspx?itemCode={sku}"
    return product.get("url") or ""

# ─────────────────────────────────────────────
# TELEGRAM — MENSAGENS
# ─────────────────────────────────────────────
async def send_price_drop(product, old_price):
    """Alerta quando um relógio JÁ VISTO baixa de preço (qualquer queda >= 1)."""
    new_price = product["price"]
    destino = _destino_bvlgari(product.get("title", ""))
    diff = old_price - new_price
    pct = (diff / old_price * 100) if old_price else 0
    link = build_link(product)
    caption = (
        f"💸 BAIXOU DE PREÇO ({product['storeName'].upper()})\n"
        f"\n⌚ {translate(product['title'])[:70]}\n"
        f"📉 De ¥{old_price:,} por ¥{new_price:,} "
        f"(−¥{diff:,} · −{pct:.1f}%)\n"
        f"💰 Agora: {convert(new_price)}\n"
        f"🔗 {link}\n"
        f"\n━━━━━━━━━━\n"
    )
    image_url = product.get("image")
    if image_url:
        try:
            await safe_photo(chat_id=destino, photo=image_url, caption=caption)
            return
        except Exception as e:
            log.warning("Falha ao enviar foto da queda (%s); só texto.", e)
    await safe_message(chat_id=destino, text=caption)


async def send_new_item(product, keyword):
    destino = _destino_bvlgari(product.get("title", ""))
    price = product["price"]
    # Cálculo mantido por baixo (histórico/uso futuro), mas NÃO exibido na mensagem.
    good_deal_flags(keyword, price)

    auction_info = ""
    if product.get("bids") is not None:
        auction_info = f"🔨 Lances: {product['bids']}"
        if product.get("buyoutPrice"):
            auction_info += f" | Compra imediata: ¥{product['buyoutPrice']:,}"
        auction_info += "\n"
    if product.get("auctionEndTime"):
        auction_info += f"🕐 Fim: {fim_leilao_txt(product['auctionEndTime'])}\n"

    link = build_link(product)
    caption = (
        f"🔔 NOVO ANÚNCIO ({product['storeName'].upper()})\n"
        
        f"\n⌚ {translate(product['title'])[:70]}\n"
        
        f"💰 {convert(price)}\n"
        
        f"{auction_info}"
        
        f"🔗 {link}\n"
        f"\n━━━━━━━━━━\n"   # separador entre anúncios
    )

    # Tenta enviar com a foto do produto; se a imagem falhar, cai pra texto.
    image_url = product.get("image")
    if image_url:
        try:
            await safe_photo(chat_id=destino, photo=image_url, caption=caption)
            return
        except Exception as e:
            log.warning("Falha ao enviar foto (%s); enviando só texto.", e)

    await safe_message(chat_id=destino, text=caption)

async def send_cartier_item(product, ct_data):
    """Alerta de Cartier (Panthère / Chronoscaph 21). Vai pro grupo."""
    price = product["price"]
    etiqueta = {"PRIORIDADE": "🔥 PRIORIDADE", "ACOMPANHAR": "👀 ACOMPANHAR (lance inicial)", "ANALISAR": "🔎 ANALISAR",
                "JUNK": "⚠️ JUNK/DEFEITO"}.get(ct_data["classificacao"], ct_data["classificacao"])
    tipo = "Leilão" if product.get("bids") is not None else "Preço fixo"
    auction_info = ""
    if product.get("bids") is not None:
        auction_info = f"🔨 Lances: {product['bids']}"
        if product.get("buyoutPrice"):
            auction_info += f" | Compra já: ¥{product['buyoutPrice']:,}"
        auction_info += "\n"
    if product.get("auctionEndTime"):
        auction_info += f"🕐 Fim: {fim_leilao_txt(product['auctionEndTime'])}\n"
    linha = f"📌 {ct_data['linha']}" + (f" | Ref: {ct_data['ref']}" if ct_data["ref"] else "")
    caption = (
        f"⌚ CARTIER — {etiqueta}\n"
        f"\n{linha}\n"
        f"📝 {translate(product['title'])[:70]}\n"
        f"💰 Compra: {convert(price)}\n"
        f"🏷️ {tipo}\n"
        f"{auction_info}"
        f"🔗 {build_link(product)}\n"
        f"\n━━━━━━━━━━\n"
    )
    image_url = product.get("image")
    if image_url:
        try:
            await safe_photo(chat_id=CHAT_ID, photo=image_url, caption=caption)
            return
        except Exception as e:
            log.warning("Falha ao enviar foto Cartier (%s); só texto.", e)
    await safe_message(chat_id=CHAT_ID, text=caption)


async def send_jlc_item(product, jl_data, titulo="JAEGER-LECOULTRE"):
    """Alerta de Jaeger-LeCoultre (e Tag Heuer/Panerai, mesmo formato). Vai pro grupo."""
    price = product["price"]
    etiqueta = {"PRIORIDADE": "🔥 PRIORIDADE", "ACOMPANHAR": "👀 ACOMPANHAR (lance inicial)", "ANALISAR": "🔎 ANALISAR",
                "JUNK": "⚠️ JUNK/DEFEITO"}.get(jl_data["classificacao"], jl_data["classificacao"])
    tipo = "Leilão" if product.get("bids") is not None else "Preço fixo"
    auction_info = ""
    if product.get("bids") is not None:
        auction_info = f"🔨 Lances: {product['bids']}"
        if product.get("buyoutPrice"):
            auction_info += f" | Compra já: ¥{product['buyoutPrice']:,}"
        auction_info += "\n"
    if product.get("auctionEndTime"):
        auction_info += f"🕐 Fim: {fim_leilao_txt(product['auctionEndTime'])}\n"
    linha_ref = f"📌 {jl_data['linha']}" + (f" | Ref: {jl_data['ref']}" if jl_data["ref"] else "")
    teto_txt = f"{jl_data['teto']:,}".replace(",", ".")
    caption = (
        f"⌚ {titulo} — {etiqueta}\n"
        f"\n{linha_ref}\n"
        f"📝 {translate(product['title'])[:70]}\n"
        f"💰 Compra: {convert(price)} (teto R$ {teto_txt})\n"
        f"🏷️ {tipo}\n"
        f"{auction_info}"
        f"🔗 {build_link(product)}\n"
        f"\n━━━━━━━━━━\n"
    )
    image_url = product.get("image")
    if image_url:
        try:
            await safe_photo(chat_id=CHAT_ID, photo=image_url, caption=caption)
            return
        except Exception as e:
            log.warning("Falha ao enviar foto JLC (%s); só texto.", e)
    await safe_message(chat_id=CHAT_ID, text=caption)


async def send_omega_item(product, om_data):
    """Alerta de Omega com classificação, linha e referência. Vai pro grupo."""
    price = product["price"]
    etiqueta = {
        "PRIORIDADE": "🔥 PRIORIDADE", "ACOMPANHAR": "👀 ACOMPANHAR (lance inicial)",
        "ANALISAR":   "🔎 ANALISAR",
        "JUNK":       "⚠️ JUNK/DEFEITO",
    }.get(om_data["classificacao"], om_data["classificacao"])

    tipo = "Leilão" if product.get("bids") is not None else "Preço fixo"
    auction_info = ""
    if product.get("bids") is not None:
        auction_info = f"🔨 Lances: {product['bids']}"
        if product.get("buyoutPrice"):
            auction_info += f" | Compra já: ¥{product['buyoutPrice']:,}"
        auction_info += "\n"
    if product.get("auctionEndTime"):
        auction_info += f"🕐 Fim: {fim_leilao_txt(product['auctionEndTime'])}\n"

    linha_ref = f"📌 {om_data['linha'] or 'Omega'}"
    if om_data["ref"]:
        linha_ref += f" | Ref: {om_data['ref']}"

    strap_line = ""
    if om_data["strap_nao_orig"]:
        strap_line = "⚠️ Pulseira possivelmente NÃO original\n"

    link = build_link(product)
    caption = (
        f"⌚ OMEGA — {etiqueta}\n"
        f"\n{linha_ref}\n"
        f"📝 {translate(product['title'])[:70]}\n"
        f"💰 Compra: {convert(price)}\n"
        f"🏷️ {tipo}\n"
        f"{auction_info}"
        f"{strap_line}"
        f"🔗 {link}\n"
        f"\n━━━━━━━━━━\n"
    )
    image_url = product.get("image")
    if image_url:
        try:
            await safe_photo(chat_id=CHAT_ID, photo=image_url, caption=caption)
            return
        except Exception as e:
            log.warning("Falha ao enviar foto Omega (%s); só texto.", e)
    await safe_message(chat_id=CHAT_ID, text=caption)


async def send_gs_item(product, gs_data):
    """Alerta de Grand Seiko com classificação, referência e faixa de venda BR."""
    price = product["price"]

    # Emoji e etiqueta por classificação
    etiqueta = {
        "PRIORIDADE": "🔥 PRIORIDADE", "ACOMPANHAR": "👀 ACOMPANHAR (lance inicial)",
        "ANALISAR":   "🔎 ANALISAR",
        "JUNK":       "⚠️ JUNK (revisar)",
    }.get(gs_data["classificacao"], gs_data["classificacao"])

    tipo = "Leilão" if product.get("bids") is not None else "Preço fixo"

    auction_info = ""
    if product.get("bids") is not None:
        auction_info = f"🔨 Lances: {product['bids']}"
        if product.get("buyoutPrice"):
            auction_info += f" | Compra já: ¥{product['buyoutPrice']:,}"
        auction_info += "\n"
    if product.get("auctionEndTime"):
        auction_info += f"🕐 Fim: {fim_leilao_txt(product['auctionEndTime'])}\n"

    ref_line = f"📌 Ref: {gs_data['ref']}" if gs_data["ref"] else "📌 Ref: (não no título)"
    if gs_data["calibre"]:
        ref_line += f" | Calibre: {gs_data['calibre']}"

    venda_line = ""
    if gs_data["sell_range"]:
        venda_line = f"📈 Venda BR (ref.): {gs_data['sell_range']}\n"

    alerta_func = ""
    if gs_data["nao_funciona"]:
        alerta_func = "🔧 Pode NÃO estar funcionando — verificar!\n"

    link = build_link(product)
    caption = (
        f"⌚ GRAND SEIKO — {etiqueta}\n"
        f"\n{ref_line}\n"
        f"📝 {translate(product['title'])[:70]}\n"
        f"💰 Compra: {convert(price)}\n"
        f"{venda_line}"
        f"🏷️ {tipo}\n"
        f"{auction_info}"
        f"{alerta_func}"
        f"🔗 {link}\n"
        f"\n━━━━━━━━━━\n"
    )
    image_url = product.get("image")
    if image_url:
        try:
            await safe_photo(chat_id=CHAT_ID, photo=image_url, caption=caption)
            return
        except Exception as e:
            log.warning("Falha ao enviar foto GS (%s); só texto.", e)
    await safe_message(chat_id=CHAT_ID, text=caption)


from zoneinfo import ZoneInfo
_TZ_BR = ZoneInfo("America/Sao_Paulo")
_TZ_JP = ZoneInfo("Asia/Tokyo")

def fim_leilao_txt(dt):
    """'07/12 15:29 em Brasília (08/12 03:29 no Japão)'. A API manda +09:00."""
    if dt is None:
        return "—"
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=_TZ_JP)
    br, jp = dt.astimezone(_TZ_BR), dt.astimezone(_TZ_JP)
    return f"{br:%d/%m %H:%M} em Brasília ({jp:%d/%m %H:%M} no Japão)"


async def send_auction_ending(item_row, hours_left):
    id_, title, price, end_time, link, *_ = item_row
    try:
        end_time = fim_leilao_txt(datetime.fromisoformat(end_time))
    except (TypeError, ValueError):
        pass
    emoji = "🚨" if hours_left <= 1 else "⏰"
    msg = (
        f"{emoji} LEILÃO ENCERRANDO EM {hours_left}H\n"
        
        f"\n {translate(title)[:70]}\n"
        
        f"💰 Lance atual: {convert(price)}\n"
        
        f"🕐 Fim: {end_time}\n"
        
        f"🔗 {link}\n"
        f"\n━━━━━━━━━━\n"   # separador entre anúncios
    )
    _tk = _ALERTA_UID.set(id_)
    try:
        await safe_message(chat_id=CHAT_ID, text=msg)
    finally:
        _ALERTA_UID.reset(_tk)

# ─────────────────────────────────────────────
# BUSCA VIA API STREAM (substitui mercari() e yahoo())
# ─────────────────────────────────────────────
# Varredura profunda: a API devolve no máx. 50 anúncios POR LOJA por página,
# ordenados por relevância — anúncio novo pode cair na página 3, 4...
# A página 1 roda todo ciclo; as páginas 2..DEEP_PAGES rodam a cada
# DEEP_EVERY ciclos (padrão: a cada 6 ciclos de 20 min = 2h).
DEEP_PAGES = int(os.getenv("DEEP_PAGES", "4"))
DEEP_EVERY = int(os.getenv("DEEP_EVERY", "6"))


def fetch_keyword(keyword, page=1):
    """Chamada síncrona à API stream — roda em thread pra não travar o loop.

    O filtro de preço vai DIRETO na API (minPrice/maxPrice): as 50 vagas de
    resultado voltam 100% dentro da faixa do Ezi, sem desperdiçar slot com
    relógio caro demais ou acessório barato.
    """
    brand = get_brand(keyword)
    max_p = BRAND_MAX_PRICE.get(brand) if brand else None

    # Grand Seiko: sem piso na API (pega leilões que começam baratos) e teto
    # geral de compra do GS. O gs_evaluate() faz a triagem fina depois.
    is_gs_kw = keyword in gs.GS_KEYWORDS
    is_om_kw = keyword in om.OMEGA_KEYWORDS
    teto_lista = md.teto_da_busca(keyword)
    if teto_lista:
        min_p = None
        max_p = round(teto_lista / JPY_TO_BRL)
    elif is_gs_kw:
        min_p = None
        max_p = int(gs.GS_MAX_COMPRA_BRL / gs.JPY_TO_BRL)   # ~R$10.000 em ¥
    elif is_om_kw:
        min_p = None
        max_p = int(om.OMEGA_MAX_COMPRA_BRL / om.JPY_TO_BRL)  # ~R$10.000 em ¥
    elif keyword in ct.CARTIER_KEYWORDS:
        min_p = None
        max_p = int(ct.CARTIER_MAX_COMPRA_BRL / ct.JPY_TO_BRL)  # teto da linha ativa (Roadster R$13.000)
    elif keyword in jl.JLC_KEYWORDS:
        min_p = None
        max_p = int(jl.JLC_MAX_COMPRA_BRL / jl.JPY_TO_BRL)      # ~R$6.800 em ¥
    elif keyword in tg.TAG_KEYWORDS:
        min_p = None
        max_p = int(tg.TAG_MAX_COMPRA_BRL / tg.JPY_TO_BRL)      # ~R$6.000 em ¥
    elif keyword in pn.PANERAI_KEYWORDS:
        min_p = None
        max_p = round(pn.PANERAI_MAX_COMPRA_BRL / pn.JPY_TO_BRL)   # R$14.000 = ¥400.000
    else:
        min_p = 20_000

    return zen_search(
        keyword,
        stores=MONITORED_STORES,
        page=page,
        page_size=50,
        min_price=min_p,
        max_price=max_p,
    )


def marca_peca(titulo):
    """(marca, linha) de uma peça/original das marcas ativas, ou (None, None)."""
    t = normaliza(titulo)
    if JLC_ATIVO and jl.is_jlc(t):
        return "Jaeger-LeCoultre", jl._linha(t)
    if GS_ATIVO and gs.is_grand_seiko(t):
        return "Grand Seiko", "Grand Seiko"
    if OMEGA_ATIVO and om.is_omega(t):
        if any(x in t for x in ("speedmaster", "speed master", "スピードマスター", "スピマス")):
            return "Omega", "Speedmaster"
        return None, None          # peça de Seamaster/Aqua Terra: linha desligada
    if CARTIER_ATIVO and ct.is_cartier(t):
        lin = linha_de("Cartier", titulo)
        return ("Cartier", lin) if lin in ct.CARTIER_LINHAS_ATIVAS else (None, None)
    if "bvlgari" in t or "ブルガリ" in t:
        return "Bvlgari", linha_de("Bvlgari", titulo)
    return None, None


async def send_peca_item(product, marca, linha):
    """Peça/original → grupo de peças (só se CHAT_ID_PECAS existir)."""
    tipo = "Leilão" if product.get("bids") is not None else "Preço fixo"
    fim = f"🕐 Fim: {fim_leilao_txt(product['auctionEndTime'])}\n" if product.get("auctionEndTime") else ""
    caption = (
        f"🔧 PEÇA / ORIGINAL — {marca}{' ' + linha if linha and linha != marca else ''}\n"
        f"\n📝 {translate(product['title'])[:90]}\n"
        f"💰 {convert(product['price'])}\n"
        f"🏷️ {tipo}\n{fim}"
        f"🔗 {build_link(product)}\n"
    )
    if product.get("image"):
        try:
            await safe_photo(chat_id=CHAT_ID_PECAS, photo=product["image"], caption=caption)
            return
        except Exception as e:
            log.warning("Falha ao enviar foto da peça (%s); só texto.", e)
    await safe_message(chat_id=CHAT_ID_PECAS, text=caption)


async def processar_peca(p, k, uid, source, silencioso=False):
    """Peça/original: painel (aba própria) + grupo de peças, se configurado."""
    if not PECAS_ATIVO:
        if p.get("bids") is not None:
            remove_auction(uid)
        _hb_stats["pecas"] = _hb_stats.get("pecas", 0) + 1
        return False
    marca, linha = marca_peca(p["title"])
    if not marca:
        return False
    teto = teto_de(marca, None, linha)
    preco_brl = int(p["price"] * JPY_TO_BRL)
    if teto and preco_brl > teto:
        return False
    if seen(uid):
        return False
    fp = content_fingerprint(p["title"], p["price"])
    if source != "yahooauction" and seen_content_fp(fp):
        save(uid)
        return False
    save(uid)
    save_content_fp(fp)
    try:
        salvar_oportunidade(
            uid=uid, marca=marca, ref=None, titulo=translate(p["title"])[:120],
            preco_brl=preco_brl, preco_jpy=p["price"],
            tipo="Leilão" if p.get("bids") is not None else "Preço fixo",
            status="PECA", venda=None, foto=p.get("image"), url=build_link(p),
            linha=linha, teto_brl=teto, categoria="peca",
            fim=p["auctionEndTime"].isoformat() if p.get("auctionEndTime") else None,
            alertado=bool(CHAT_ID_PECAS) and not silencioso, titulo_orig=p["title"],
        )
    except Exception as e:
        log.warning("Falha ao salvar peça: %s", e)
    if CHAT_ID_PECAS and not silencioso:
        await send_peca_item(p, marca, linha)
        await asyncio.sleep(3)
    return True


def vendido(p):
    """A API marca anúncio esgotado/vendido nestes campos. Mercari e Rakuma
    mostram availableQuantity=1 enquanto à venda e 0 quando vendido."""
    raw = p.get("raw") or {}
    if raw.get("isOutOfStock") or raw.get("isNotForSale"):
        return True
    if p.get("storeName") in ("Mercari", "Rakuma") and raw.get("availableQuantity") == 0:
        return True
    return False


# ── SnkrDunk: a busca não diz se já vendeu; só a página do anúncio diz ──
# 26/12/2026: "この商品は別サービスで売り切れました" (ícone deemed-sale). Os "Sold out"
# de outros tamanhos/anúncios na mesma página NÃO contam.
_SNKR_VENDIDO = re.compile(r"deemed-sale|この商品は[^<\"]{0,30}売り切れ")
SNKR_RECHECAR_H = 12        # anúncio que está no painel é conferido a cada 12h
SNKR_POR_CICLO = 40
_snkr_stats = {"a_venda": 0, "vendidos": 0, "sem_resposta": 0, "ultimo_erro": None}


def _snkr_pagina(url):
    """True = vendido, False = à venda, None = não deu pra saber."""
    import requests
    try:
        r = requests.get(url, timeout=15, headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                          "(KHTML, like Gecko) Chrome/124.0 Safari/537.36",
            "Accept-Language": "ja"})
        if r.status_code in (404, 410):
            return True
        r.raise_for_status()
        r.encoding = "utf-8"
        if _SNKR_VENDIDO.search(r.text):
            return True
        if "¥" not in r.text and "￥" not in r.text:     # página sem o anúncio (bloqueio/erro)
            raise ValueError("página sem preço")
        return False
    except Exception as e:
        _snkr_stats["ultimo_erro"] = str(e)[:120]
        return None


async def snkr_vendido(url):
    v = await asyncio.to_thread(_snkr_pagina, url) if (url or "").startswith("https://snkrdunk.com/") else None
    _snkr_stats["sem_resposta" if v is None else "vendidos" if v else "a_venda"] += 1
    await asyncio.sleep(1.5)
    return v


async def faxina_snkr():
    """Tira do painel os anúncios da SnkrDunk que já venderam."""
    agora = _time.time()
    n = saiu = 0
    for uid, url in cursor.execute(
            "SELECT uid, url FROM oportunidades WHERE uid LIKE 'SnkrDunk:%' ORDER BY ts DESC").fetchall():
        if agora - float(meta_get("snkr:" + uid) or 0) < SNKR_RECHECAR_H * 3600:
            continue
        if n >= SNKR_POR_CICLO:
            break
        n += 1
        v = await snkr_vendido(url)
        if v is None:
            continue
        if v:
            cursor.execute("DELETE FROM oportunidades WHERE uid=?", (uid,))
            cursor.execute("DELETE FROM meta WHERE k=?", ("snkr:" + uid,))
            conn.commit()
            saiu += 1
        else:
            meta_set("snkr:" + uid, agora)
    if n:
        log.info("SnkrDunk: %s conferidos, %s já vendidos saíram do painel.", n, saiu)


async def processar_produto(p, k, silencioso=False):
    """Avalia um anúncio e alerta se for novo. Devolve True se era novo.

    silencioso=True: grava no painel e no banco, mas NÃO manda no Telegram
    (usado na 1ª varredura profunda, pra não despejar centenas de anúncios
    antigos de uma vez).
    """
    _is_auction = p.get("bids") is not None
    if vendido(p):
        _hb_stats["vendidos"] = _hb_stats.get("vendidos", 0) + 1
        return False
    desc = p["raw"].get("description", "")
    # Grand Seiko, Omega e Cartier têm avaliação própria (categorias separadas).
    # Modelo adicionado pelo Telegram passa na frente do módulo da marca. Com
    # referência, o teto da lista é o que vale (não cai no teto do módulo).
    _mod = md.casar(p["title"])
    md_data = md.avaliar(_mod, p["title"], p["price"], is_auction=_is_auction) if _mod else None
    is_md = md_data is not None
    if _mod and _mod["ref"] and not is_md:
        if _is_auction:
            remove_auction(f'{p["storeName"]}:{p["sku"]}')
        return False
    gs_data = gs.gs_evaluate(p["title"], p["price"], desc, is_auction=_is_auction) if (GS_ATIVO and not is_md) else None
    is_gs = gs_data is not None
    om_data = None if (is_md or is_gs or not OMEGA_ATIVO) else om.omega_evaluate(p["title"], p["price"], desc, is_auction=_is_auction)
    is_om = om_data is not None
    ct_data = None if (is_md or is_gs or is_om or not CARTIER_ATIVO) else ct.cartier_evaluate(p["title"], p["price"], desc, is_auction=_is_auction)
    is_ct = ct_data is not None
    jl_data = None if (is_md or is_gs or is_om or is_ct or not JLC_ATIVO) else jl.jlc_evaluate(p["title"], p["price"], desc, is_auction=_is_auction)
    is_jl = jl_data is not None
    tg_data = None if (is_md or is_gs or is_om or is_ct or is_jl or not TAG_ATIVO) else tg.tag_evaluate(p["title"], p["price"], desc, is_auction=_is_auction)
    is_tg = tg_data is not None
    pn_data = None if (is_md or is_gs or is_om or is_ct or is_jl or is_tg or not PANERAI_ATIVO) else pn.panerai_evaluate(p["title"], p["price"], desc, is_auction=_is_auction)
    is_pn = pn_data is not None

    uid    = f'{p["storeName"]}:{p["sku"]}'
    source = p["storeName"].lower()

    # Não é relógio das marcas com módulo: pode ser PEÇA/original (vai pra
    # aba própria) ou LIXO (descarta). Relógio Bvlgari segue pro valid().
    if not (is_md or is_gs or is_om or is_ct or is_jl or is_tg or is_pn):
        _cat, _ = classificar(p["title"])
        if _cat == "peca":
            if _is_auction:
                remove_auction(uid)
            return await processar_peca(p, k, uid, source, silencioso)
        if _cat == "lixo":
            if _is_auction:
                remove_auction(uid)
            return False

    # Se não é GS/Omega/Cartier/JLC, aplica o filtro normal (Bvlgari).
    if not is_md and not is_gs and not is_om and not is_ct and not is_jl and not is_tg and not is_pn and not valid(p["title"], desc, p["price"], is_auction=_is_auction):
        if _is_auction:
            remove_auction(uid)   # lance passou do teto: para de avisar
        return False

    if seen(uid):
        # Leilões: lance sobe, não é "queda"; só atualiza o lance
        # atual (usado no aviso de "leilão encerrando").
        if source == "yahooauction":
            update_auction_price(uid, p["price"])
            return False
        # Preço fixo já visto: compara com o último preço registrado.
        prev = get_sku_price(uid)
        if prev is not None and p["price"] < prev:
            if source == "snkrdunk":
                v = await snkr_vendido(build_link(p))
                if v:
                    cursor.execute("DELETE FROM oportunidades WHERE uid=?", (uid,))
                    set_sku_price(uid, p["price"])
                    return False
                silencioso = silencioso or v is None
            if not silencioso:
                _tk = _ALERTA_UID.set(uid)
                try:
                    await send_price_drop(p, prev)
                finally:
                    _ALERTA_UID.reset(_tk)
                await asyncio.sleep(1)
            set_sku_price(uid, p["price"])
            save_price_history(k, p["price"], source)
            atualizar_preco_painel(uid, p["price"], prev)
        elif prev is None or p["price"] != prev:
            set_sku_price(uid, p["price"])  # registra/atualiza base
            if prev is not None:
                atualizar_preco_painel(uid, p["price"])
        return False

    # Dedup por CONTEÚDO: mesmo relógio em outra loja = não repete.
    # (Leilões do Yahoo escapam da dedup: cada leilão é único e o
    #  lance muda, então continuam alertando normalmente.)
    fp = content_fingerprint(p["title"], p["price"])
    if source != "yahooauction" and seen_content_fp(fp):
        save(uid)  # marca o sku pra não reprocessar, mas não alerta
        return False

    if source == "snkrdunk":
        v = await snkr_vendido(build_link(p))
        if v:
            save(uid)
            _hb_stats["vendidos"] = _hb_stats.get("vendidos", 0) + 1
            return False
        if v is None:            # não deu pra conferir: só painel, sem Telegram
            silencioso = True
        else:
            meta_set("snkr:" + uid, _time.time())

    save(uid)
    save_content_fp(fp)
    set_sku_price(uid, p["price"])   # base para detectar quedas futuras
    save_price_history(k, p["price"], source)

    # EndTime nativo da API → salva pro monitor de leilões
    if p.get("auctionEndTime"):
        save_auction(uid, p["title"], p["price"],
                     p["auctionEndTime"].isoformat(), build_link(p))

    # Leilão começa em ¥1: lance bem abaixo do teto no começo não diz nada
    # sobre o preço final → ACOMPANHAR em vez de PRIORIDADE (16/12).
    _dados = md_data or gs_data or om_data or ct_data or jl_data or tg_data or pn_data
    if _is_auction and _dados and _dados.get("classificacao") == "PRIORIDADE":
        _mc = "Grand Seiko" if is_gs else "Omega" if is_om else "Cartier" if is_ct else "Jaeger-LeCoultre" if is_jl else "Tag Heuer" if is_tg else "Panerai"
        _teto = md_data["teto"] if is_md else teto_de(_mc, _dados.get("ref"), _dados.get("linha") or _mc)
        if _teto and p["price"] * JPY_TO_BRL < LANCE_BAIXO_PCT * _teto:
            _dados["classificacao"] = "ACOMPANHAR"

    if is_md:
        _marca, _ref, _status, _venda = md_data["marca"], None, md_data["classificacao"], None
        _linha = md_data["linha"]
        envio = send_jlc_item(p, md_data, titulo=_marca.upper())
    elif is_gs:
        _marca, _ref, _status, _venda = "Grand Seiko", gs_data.get("ref"), gs_data.get("classificacao"), gs_data.get("sell_range")
        _linha = "Grand Seiko"
        envio = send_gs_item(p, gs_data)
    elif is_om:
        _marca, _ref, _status, _venda = "Omega", om_data.get("ref"), om_data.get("classificacao"), None
        _linha = om_data.get("linha")
        envio = send_omega_item(p, om_data)
    elif is_ct:
        _marca, _ref, _status, _venda = "Cartier", ct_data.get("ref"), ct_data.get("classificacao"), None
        _linha = ct_data.get("linha")
        envio = send_cartier_item(p, ct_data)
    elif is_jl:
        _marca, _ref, _status, _venda = "Jaeger-LeCoultre", jl_data.get("ref"), jl_data.get("classificacao"), None
        _linha = jl_data.get("linha")
        envio = send_jlc_item(p, jl_data)
    elif is_tg:
        _marca, _ref, _status, _venda = "Tag Heuer", tg_data.get("ref"), tg_data.get("classificacao"), None
        _linha = tg_data.get("linha")
        envio = send_jlc_item(p, tg_data, titulo="TAG HEUER")
    elif is_pn:
        _marca, _ref, _status, _venda = "Panerai", pn_data.get("ref"), pn_data.get("classificacao"), None
        _linha = pn_data.get("linha")
        envio = send_jlc_item(p, pn_data, titulo="PANERAI")
    else:
        _marca, _ref, _status, _venda = "Bvlgari", None, "ANALISAR", None
        _linha = linha_de("Bvlgari", p["title"])
        envio = send_new_item(p, k)

    if silencioso:
        envio.close()   # não envia (evita o aviso "coroutine never awaited")
    else:
        _tk = _ALERTA_UID.set(uid)
        try:
            await envio
        finally:
            _ALERTA_UID.reset(_tk)

    # Salva a oportunidade pra landing page (buffer circular).
    try:
        _tipo = "Leilão" if _is_auction else "Preço fixo"
        salvar_oportunidade(
            uid=uid, marca=_marca, ref=_ref,
            titulo=translate(p["title"])[:120],
            preco_brl=int(p["price"] * JPY_TO_BRL), preco_jpy=p["price"],
            tipo=_tipo, status=_status, venda=_venda,
            foto=p.get("image"), url=build_link(p),
            linha=_linha or linha_de(_marca, p["title"]),
            teto_brl=md_data["teto"] if is_md else None,
            fim=p["auctionEndTime"].isoformat() if p.get("auctionEndTime") else None,
            alertado=not silencioso, titulo_orig=p["title"],
        )
    except Exception as e:
        log.warning("Falha ao salvar oportunidade: %s", e)

    _hb_stats["novos"] += 1
    if not silencioso:
        await asyncio.sleep(3)   # respiro entre mensagens (evita flood control)
    return True


async def buscar_modelos_novos():
    """Busca na hora os modelos recém-adicionados. O que já está à venda vai pro
    painel e sai num resumo só (sem alertar um por um). Se a busca falhar, o
    modelo continua pendente e tenta de novo no próximo ciclo."""
    for m in md.pendentes():
        achados = {}
        try:
            for k in m["keywords"]:
                for pg in range(1, DEEP_PAGES + 1):
                    prods = await asyncio.to_thread(fetch_keyword, k, pg)
                    if not prods:
                        break
                    _hb_stats["ok"] += 1
                    _hb_stats["last_ok_ts"] = _time.time()
                    for p in prods:
                        x = md.casar(p["title"])
                        if not x or x["id"] != m["id"] or vendido(p):
                            continue
                        dados = md.avaliar(x, p["title"], p["price"], is_auction=p.get("bids") is not None)
                        if not dados:
                            continue
                        uid = f'{p["storeName"]}:{p["sku"]}'
                        # Visto antes (quando a linha estava ligada) mas fora do painel: volta,
                        # a não ser que alguém tenha marcado 👎 Lixo.
                        if seen(uid) and not cursor.execute(
                                "SELECT 1 FROM oportunidades WHERE uid=? UNION SELECT 1 FROM feedback WHERE uid=?",
                                (uid, uid)).fetchone():
                            cursor.execute("DELETE FROM seen WHERE id=?", (uid,))
                            cursor.execute("DELETE FROM seen_content WHERE fp=?",
                                           (content_fingerprint(p["title"], p["price"]),))
                            conn.commit()
                        await processar_produto(p, k, silencioso=True)
                        if cursor.execute("SELECT 1 FROM oportunidades WHERE uid=?", (uid,)).fetchone():
                            cursor.execute("UPDATE oportunidades SET linha=?, teto_brl=? WHERE uid=?",
                                           (m["nome"], m["teto"], uid))
                            conn.commit()
                            achados[uid] = (p, dados)
                    await asyncio.sleep(3)
        except Exception as e:
            _hb_stats["erros"] += 1
            log.warning("Modelo novo %s %s: busca falhou (%s); tento no próximo ciclo.", m["marca"], m["nome"], e)
            continue
        for k in m["keywords"]:
            meta_set("kw:" + k, datetime.now(timezone.utc).isoformat())
        # removido ou com teto mudado durante a busca: não responde com dado velho
        atual = next((x for x in md.listar() if x["id"] == m["id"]), None)
        if not atual:
            cursor.execute("DELETE FROM oportunidades WHERE marca=? AND linha=?", (m["marca"], m["nome"]))
            conn.commit()
            continue
        if atual["teto"] != m["teto"]:
            _MODELO_NOVO.set()
            continue
        md.concluir(m)
        fixos = sorted((v for v in achados.values() if v[0].get("bids") is None and v[1]["classificacao"] != "JUNK"),
                       key=lambda v: v[0]["price"])
        n_lei = sum(1 for v in achados.values() if v[0].get("bids") is not None)
        log.info("Modelo novo %s %s: %s à venda, %s leilões.", m["marca"], m["nome"], len(achados) - n_lei, n_lei)
        txt = f"🆕 {m['marca']} {m['nome']} — até R$ {md.fmt(m['teto'])}\n\n"
        if achados:
            txt += (f"À venda agora dentro do teto: {len(achados) - n_lei} em preço fixo e {n_lei} em leilão. "
                    f"Está tudo no painel.\n")
            if fixos:
                txt += "\nMais baratos:\n" + "\n".join(
                    f"• R$ {md.fmt(d['preco_brl'])} — {build_link(p)}" for p, d in fixos[:3]) + "\n"
        else:
            txt += "Nada à venda dentro do teto agora.\n"
        txt += "\nDaqui pra frente, aviso aqui quando aparecer um novo."
        await safe_message(chat_id=m["chat"] or CHAT_ID, text=txt, disable_web_page_preview=True)


async def search_loop():
    """Loop unificado: 1 request por keyword (e por página) cobre todas as lojas."""
    consecutive_errors = 0
    ciclo = 0

    while True:
        ciclo += 1
        # 1º ciclo depois de subir já é profundo; depois, a cada DEEP_EVERY.
        profundo = DEEP_PAGES > 1 and (ciclo - 1) % max(DEEP_EVERY, 1) == 0
        semente = profundo and meta_get("deep_seeded") is None
        novos_silenciosos = 0
        kws_semeadas = []
        paginas = range(1, DEEP_PAGES + 1) if profundo else range(1, 2)
        if profundo:
            log.info("Ciclo %s: varredura profunda (páginas 1-%s)%s.", ciclo, DEEP_PAGES,
                     " — 1ª vez, páginas extras vão só pro painel" if semente else "")

        if ciclo == 1:      # ao subir, limpa os vendidos sem esperar o ciclo inteiro
            try:
                await faxina_snkr()
            except Exception as e:
                log.warning("Faxina da SnkrDunk falhou: %s", e)
        await buscar_modelos_novos()
        for k in KEYWORDS + [x for m in md.listar() for x in m["keywords"]]:
            if _MODELO_NOVO.is_set():     # /add no meio do ciclo: passa na frente
                _MODELO_NOVO.clear()
                await buscar_modelos_novos()
            kw_ok = False
            for pg in paginas:
                try:
                    products = await asyncio.to_thread(fetch_keyword, k, pg)
                    consecutive_errors = 0
                    _hb_stats["ok"] += 1
                    _hb_stats["last_ok_ts"] = _time.time()
                    if _hb_stats["alerted_down"]:
                        # Estava em falha e voltou — avisa recuperação.
                        _hb_stats["alerted_down"] = False
                        try:
                            await safe_message(chat_id=CHAT_ID,
                                text="✅ Bot recuperado — buscas voltaram a funcionar.")
                        except Exception:
                            pass
                except Exception as e:
                    consecutive_errors += 1
                    log.warning("Busca falhou para %r (pág. %s): %s", k, pg, e)
                    # Backoff progressivo se o Cloudflare começar a bloquear
                    _hb_stats["erros"] += 1
                    if consecutive_errors >= 3:
                        log.error("3 falhas seguidas — pausando 15 min (possível bloqueio).")
                        if not _hb_stats["alerted_down"]:
                            _hb_stats["alerted_down"] = True
                            try:
                                await safe_message(chat_id=CHAT_ID,
                                    text=("⚠️ ATENÇÃO: 3 buscas falharam seguidas "
                                          "(possível bloqueio Cloudflare). O bot vai "
                                          "tentar o CapSolver automaticamente e pausar "
                                          "15 min. Você será avisado se recuperar."))
                            except Exception:
                                pass
                        await asyncio.sleep(900)
                        consecutive_errors = 0
                    break   # pula as próximas páginas desta keyword

                kw_ok = True
                if not products:
                    break   # acabaram os resultados desta keyword

                kw_nova = meta_get("kw:" + k) is None and k not in KW_SEM_SEMENTE
                silencioso = (semente and pg > 1) or kw_nova
                for p in products:
                    try:
                        if await processar_produto(p, k, silencioso=silencioso) and silencioso:
                            novos_silenciosos += 1
                    except Exception as e:
                        log.warning("Falha ao processar %s:%s: %s",
                                    p.get("storeName"), p.get("sku"), e)

                await asyncio.sleep(5)       # respiro entre requisições
            if kw_ok and meta_get("kw:" + k) is None:
                meta_set("kw:" + k, datetime.now(timezone.utc).isoformat())
                if k not in KW_SEM_SEMENTE:   # essas alertaram normalmente
                    kws_semeadas.append(k)

        if semente:
            meta_set("deep_seeded", datetime.now(timezone.utc).isoformat())
            log.info("Varredura profunda inicial: %s anúncios novos foram pro painel.",
                     novos_silenciosos)
            if novos_silenciosos:
                try:
                    await safe_message(chat_id=CHAT_ID, text=(
                        f"🔎 Varredura ampliada: o bot agora lê até {DEEP_PAGES} páginas "
                        f"de resultado por busca. Achei {novos_silenciosos} anúncios que "
                        f"estavam fora do radar — coloquei todos no painel (sem alertar "
                        f"aqui um por um). Daqui pra frente, novidades chegam normalmente."))
                except Exception:
                    pass

        if kws_semeadas and not semente:
            log.info("Keywords novas semeadas (só painel): %s — %s anúncios.", kws_semeadas, novos_silenciosos)
            try:
                await safe_message(chat_id=CHAT_ID, text=(
                    f"🆕 Buscas novas ligadas ({len(kws_semeadas)}). Coloquei {novos_silenciosos} "
                    f"anúncios que já estavam à venda direto no painel, sem alertar aqui um por um. "
                    f"Daqui pra frente, só novidades chegam no Telegram."))
            except Exception:
                pass

        # Heartbeat periódico: sinal de vida + resumo.
        agora = _time.time()
        if agora - _hb_stats["last"] >= HEARTBEAT_HOURS * 3600:
            _hb_stats["last"] = agora
            try:
                await safe_message(chat_id=CHAT_ID, text=(
                    f"💓 Bot ativo. Últimas {HEARTBEAT_HOURS:.0f}h: "
                    f"{_hb_stats['ok']} buscas OK, {_hb_stats['novos']} novos, "
                    f"{_hb_stats['erros']} erros, {_hb_stats.get('vendidos', 0)} já vendidos ignorados."))
            except Exception:
                pass
            _hb_stats.update({"ok": 0, "novos": 0, "erros": 0, "vendidos": 0})

        _hb_stats["last_cycle_ts"] = _time.time()
        try:
            limpar_antigos()
            await faxina_snkr()
        except Exception as e:
            log.warning("Faxina do painel falhou: %s", e)
        log.info("Ciclo %s completo. Próximo em %ss.", ciclo, POLL_INTERVAL)
        fim_espera = _time.time() + POLL_INTERVAL
        while (falta := fim_espera - _time.time()) > 0:
            try:
                await asyncio.wait_for(_MODELO_NOVO.wait(), falta)
            except asyncio.TimeoutError:
                break
            _MODELO_NOVO.clear()
            await buscar_modelos_novos()


# ─────────────────────────────────────────────
# WATCHLIST — itens específicos vigiados p/ QUEDA DE PREÇO
# (fora do funil normal: sem filtros de marca/teto; qualquer queda alerta)
# ─────────────────────────────────────────────
WATCHLIST = [
    # (vazio) — Tudor Hydronaut removido a pedido do Ezi.
    # Para vigiar um item, adicione: {"label","query","store","sku"}
]

def get_watch_price(sku):
    cursor.execute("SELECT last_price FROM watch_prices WHERE sku=?", (sku,))
    row = cursor.fetchone()
    return row[0] if row else None

def set_watch_price(sku, price):
    cursor.execute("INSERT OR REPLACE INTO watch_prices VALUES (?,?)", (sku, price))
    conn.commit()

async def watchlist_loop():
    """Vigia os itens da WATCHLIST a cada 30 min e alerta em QUALQUER queda."""
    while True:
        for item in WATCHLIST:
            try:
                produtos = await asyncio.to_thread(
                    zen_search, item["query"],
                    stores=[item["store"]], page_size=50,
                )
            except Exception as e:
                log.warning("Watchlist: busca falhou para %r: %s", item["label"], e)
                continue

            achado = next((p for p in produtos if p["sku"] == item["sku"]), None)
            if achado is None:
                log.info("Watchlist: %s não apareceu na busca (vendido? fora do top 50?).",
                         item["label"])
                continue

            preco_atual  = achado["price"]
            preco_antigo = get_watch_price(item["sku"])

            if preco_antigo is None:
                set_watch_price(item["sku"], preco_atual)
                log.info("Watchlist: %s registrado a ¥%s.", item["label"], f"{preco_atual:,}")
            elif preco_atual < preco_antigo:
                msg = (
                    f"💸 BAIXOU DE PREÇO — {item['label']}\n"
                    f"\n⌚ {translate(achado['title'])[:70]}\n"
                    f"📉 De ¥{preco_antigo:,} por ¥{preco_atual:,} "
                    f"(−¥{preco_antigo - preco_atual:,})\n"
                    f"💰 Agora: {convert(preco_atual)}\n"
                    f"🔗 {achado.get('url') or ''}\n"
                )
                await safe_message(chat_id=CHAT_ID, text=msg)
                set_watch_price(item["sku"], preco_atual)
            elif preco_atual > preco_antigo:
                set_watch_price(item["sku"], preco_atual)  # subiu: atualiza base

        await asyncio.sleep(1_800)  # 30 min


# ─────────────────────────────────────────────
# MONITOR DE LEILÕES (idêntico à v1)
# ─────────────────────────────────────────────
async def auction_monitor_loop():
    """Verifica leilões salvos e alerta faltando 24h e 1h para o fim."""
    while True:
        now      = datetime.now(timezone.utc)
        auctions = get_active_auctions()

        for row in auctions:
            id_, title, price, end_time_str, link, alerted24, alerted1 = row

            if not end_time_str:
                continue
            _da_lista = md.casar(title or "") is not None
            if not _da_lista and ct.linha_pausada(title):   # linha desligada: não avisa "encerrando"
                continue
            if not _da_lista and not GS_ATIVO and gs.is_grand_seiko(normaliza(title or "")):
                continue                  # Grand Seiko desligado: idem

            try:
                end_dt = datetime.fromisoformat(end_time_str)
                if end_dt.tzinfo is None:
                    end_dt = end_dt.replace(tzinfo=timezone.utc)
                hours_left = (end_dt - now).total_seconds() / 3600

                if hours_left < 0:
                    remove_auction(id_)
                    continue

                if hours_left <= 1 and not alerted1:
                    await send_auction_ending(row, 1)
                    mark_alerted(id_, "alerted1")

                elif hours_left <= 24 and not alerted24:
                    await send_auction_ending(row, 24)
                    mark_alerted(id_, "alerted24")

            except Exception:
                continue

        await asyncio.sleep(1_800)   # verifica a cada 30 min

# ─────────────────────────────────────────────
# ENTRY POINT
# ─────────────────────────────────────────────
# ─────────────────────────────────────────────
# SERVIDOR WEB — serve os dados pra landing page
# ─────────────────────────────────────────────
async def start_web_server():
    """Sobe um servidor HTTP leve que serve /dados.json e a página.
    Roda em paralelo com o scraper (mesmo event loop)."""
    from aiohttp import web
    import json as _json

    async def dados_json(request):
        ops = listar_oportunidades()
        resp = web.Response(
            text=_json.dumps(ops, ensure_ascii=False),
            content_type="application/json",
            headers={"Access-Control-Allow-Origin": "*",   # deixa a página ler
                     "Cache-Control": "no-store"},
        )
        resp.enable_compression()   # ~900 KB → ~150 KB (o painel baixa a cada 3 min)
        return resp

    async def health(request):
        """Saúde de verdade: 200 só se uma busca deu certo recentemente.
        Um monitor externo (ex.: UptimeRobot) consultando /health avisa
        se o bot morrer, travar ou o Railway desligar o serviço."""
        agora = _time.time()
        limite = 2 * POLL_INTERVAL + 1800          # ~1h10 com poll de 20 min
        ref = _hb_stats["last_ok_ts"] or _hb_stats["inicio"]
        atraso = int(agora - ref)
        corpo = _json.dumps({
            "ok": atraso <= limite,
            "segundos_desde_ultima_busca_ok": atraso if _hb_stats["last_ok_ts"] else None,
            "segundos_no_ar": int(agora - _hb_stats["inicio"]),
            "erros_desde_heartbeat": _hb_stats["erros"],
            "banco_mb": round(os.path.getsize(DB_PATH) / 1e6, 1) if os.path.exists(DB_PATH) else None,
            "snkrdunk": _snkr_stats,
            "itens_no_painel": cursor.execute("SELECT COUNT(*) FROM oportunidades").fetchone()[0],
        })
        return web.Response(text=corpo, content_type="application/json",
                            status=200 if atraso <= limite else 503)

    async def index(request):
        # serve a página se o arquivo existir; senão, um aviso simples.
        try:
            with open("painel.html", encoding="utf-8") as f:
                return web.Response(text=f.read(), content_type="text/html",
                                    headers={"Cache-Control": "no-cache"})
        except FileNotFoundError:
            return web.Response(text="Radar rodando. Dados em /dados.json",
                                content_type="text/plain")

    app = web.Application()
    app.router.add_get("/", index)
    app.router.add_get("/dados.json", dados_json)
    app.router.add_get("/health", health)

    async def config_json(request):
        return web.Response(text=_json.dumps({"jpy_brl_bot": JPY_TO_BRL,
                                              "poll_s": POLL_INTERVAL}),
                            content_type="application/json")
    app.router.add_get("/config.json", config_json)

    async def lixo_post(request):
        """👎 Lixo pelo painel: {"uid": "..."}"""
        try:
            uid = str((await request.json()).get("uid", ""))[:120]
        except Exception:
            uid = ""
        if not uid or not cursor.execute("SELECT 1 FROM oportunidades WHERE uid=?", (uid,)).fetchone():
            return web.json_response({"ok": False}, status=404)
        marcar_lixo(uid, "painel", "painel")
        return web.json_response({"ok": True})
    app.router.add_post("/lixo", lixo_post)

    async def feedback_json(request):
        """Anúncios marcados como 👎 Lixo (mais novos primeiro) — base pra afinar o filtro."""
        cols = ["uid", "marca", "titulo", "titulo_orig", "url", "preco_brl", "status", "quem", "origem", "ts"]
        rows = cursor.execute(f"SELECT {','.join(cols)} FROM feedback ORDER BY ts DESC LIMIT 500").fetchall()
        return web.Response(text=_json.dumps([dict(zip(cols, r)) for r in rows], ensure_ascii=False),
                            content_type="application/json", headers={"Cache-Control": "no-store"})
    app.router.add_get("/feedback.json", feedback_json)

    async def precos_japao(request):
        """Resumo do preço de compra no Japão por marca/linha (preço fixo, relógio,
        o que está no painel = últimos ~30 dias). Base pra comparar com o Brasil."""
        rows = cursor.execute("""SELECT marca, COALESCE(linha, marca), preco_brl FROM oportunidades
                                 WHERE COALESCE(categoria,'relogio')='relogio' AND tipo != 'Leilão'
                                 AND preco_brl > 0""").fetchall()
        g = {}
        for marca, linha, p in rows:
            g.setdefault((marca, linha), []).append(p)
        def q(v, f):
            v = sorted(v); return v[min(len(v) - 1, int(f * (len(v) - 1) + 0.5))]
        out = [{"marca": k[0], "linha": k[1], "n": len(v), "min": min(v), "p25": q(v, .25),
                "mediana": q(v, .5), "p75": q(v, .75)} for k, v in g.items()]
        out.sort(key=lambda x: (x["marca"], -x["n"]))
        return web.json_response({"cambio_jpy_brl": JPY_TO_BRL, "itens": out},
                                 headers={"Cache-Control": "no-store"})
    app.router.add_get("/precos_japao.json", precos_japao)

    async def amostra(request):
        """TEMPORÁRIO (diagnóstico de anúncio vendido): campos brutos que a API
        devolve. /amostra?q=omega+speedmaster&n=3"""
        q = request.query.get("q", "omega speedmaster")[:60]
        n = min(int(request.query.get("n", "3")), 8)
        if request.query.get("stats"):
            paginas = min(int(request.query.get("pages", "1")), 4)
            est = {}
            for pg in range(1, paginas + 1):
                try:
                    prods = await asyncio.to_thread(fetch_keyword, q, pg)
                except Exception as e:
                    est["erro_pag_%s" % pg] = str(e)
                    break
                for p in prods:
                    raw = p["raw"]
                    e = est.setdefault(p["storeName"], {"total": 0, "isOutOfStock": 0,
                                                        "isNotForSale": 0, "qtd0": 0, "vendido": 0})
                    e["total"] += 1
                    e["isOutOfStock"] += bool(raw.get("isOutOfStock"))
                    e["isNotForSale"] += bool(raw.get("isNotForSale"))
                    e["qtd0"] += raw.get("availableQuantity") == 0
                    e["vendido"] += vendido(p)
                await asyncio.sleep(2)
            return web.Response(text=_json.dumps(est), content_type="application/json")
        try:
            prods = await asyncio.to_thread(fetch_keyword, q, 1)
        except Exception as e:
            return web.Response(text=_json.dumps({"erro": str(e)}), content_type="application/json")
        por_loja = {}
        for p in prods:
            lst = por_loja.setdefault(p["storeName"], [])
            if len(lst) < n:
                raw = p["raw"]
                lst.append({k: (v if not isinstance(v, (list, dict)) or k in ("additionalData", "seller")
                                else f"<{type(v).__name__} {len(v)}>")
                            for k, v in raw.items() if k not in ("description",)})
        return web.Response(text=_json.dumps(por_loja, ensure_ascii=False, default=str),
                            content_type="application/json")
    app.router.add_get("/amostra", amostra)

    runner = web.AppRunner(app)
    await runner.setup()
    port = int(os.getenv("PORT", "8080"))
    site = web.TCPSite(runner, "0.0.0.0", port)
    await site.start()
    log.info("Servidor web ativo na porta %s (/dados.json).", port)


def modelos_2512():
    """Uma vez: primeiros modelos da lista, pedidos pelo Ezi em 25/12/2026."""
    if meta_get("modelos_2512"):
        return
    md.adicionar("Omega", "Seamaster 2561.80", 7000, quem="Ezi")
    md.adicionar("Omega", "Seamaster 2531.80", 8000, quem="Ezi")
    meta_set("modelos_2512", "1")


def bond41_2512():
    """Uma vez: Bond 41mm (2531.80) com o mesmo teto dos Speedmaster 3510."""
    if meta_get("bond41_2512"):
        return
    md.adicionar("Omega", "Seamaster 2531.80", om.OMEGA_REF_MAX_BRL["351050"], quem="Ezi")
    meta_set("bond41_2512", "1")


async def main():
    modelos_2512()
    bond41_2512()
    try:
        marcar_keywords_existentes()
        limpar_lixo_painel()
        preencher_campos_painel()
        ajustes_1612()
        limpar_panerai()
        limpar_antigos(compactar=True)
    except Exception as e:
        log.warning("Painel: falha ao arrumar oportunidades antigas: %s", e)
    log.info("ZenScrapperBot v2 iniciado — API stream | %s keywords | poll=%ss",
             len(KEYWORDS), POLL_INTERVAL)
    await asyncio.gather(
        start_web_server(),
        search_loop(),
        auction_monitor_loop(),
        watchlist_loop(),
        escutar_botoes(),
    )

asyncio.run(main())
