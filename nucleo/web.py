"""Peças comuns das páginas: login, permissões, mensagens, datas e modelos."""

import hashlib
import hmac
import secrets
from datetime import date, datetime
from pathlib import Path
from datetime import timedelta, timezone
from zoneinfo import ZoneInfo

from fastapi import Request
from fastapi.templating import Jinja2Templates

from . import db

try:
    FUSO = ZoneInfo("America/Sao_Paulo")
except Exception:  # Windows sem o pacote tzdata: usa UTC-3 fixo (Brasil não tem horário de verão desde 2019)
    FUSO = timezone(timedelta(hours=-3))

# Módulos do sistema: chave, nome, descrição curta e endereço
MODULOS = [
    {"chave": "deliberacao", "nome": "Ficha de deliberação", "curto": "Deliberação",
     "descricao": "Gerar a ficha do aluno a partir do boletim da SED", "url": "/deliberacao",
     "icone": "📄"},
    {"chave": "biblioteca", "nome": "Biblioteca",
     "descricao": "Livros, empréstimos e devoluções", "url": "/biblioteca", "icone": "📚"},
    {"chave": "ponto", "nome": "Ponto",
     "descricao": "Registro de entrada e saída dos funcionários", "url": "/ponto", "icone": "🕘"},
    {"chave": "refeitorio", "nome": "Refeitório",
     "descricao": "Estoque de alimentos e pedidos", "url": "/refeitorio", "icone": "🍽️"},
    {"chave": "alunos", "nome": "Alunos",
     "descricao": "Cadastro de alunos usado na biblioteca e na ficha", "url": "/alunos",
     "icone": "🎒"},
]
NOMES_MODULOS = {m["chave"]: m["nome"] for m in MODULOS}

templates = Jinja2Templates(directory=str(Path(__file__).resolve().parent.parent / "templates"))


# ------------------------------------------------------------------ datas

def agora() -> datetime:
    return datetime.now(FUSO).replace(tzinfo=None, microsecond=0)


def hoje() -> date:
    return agora().date()


def agora_txt() -> str:
    return agora().strftime("%Y-%m-%d %H:%M:%S")


def data_br(v) -> str:
    """'2026-11-26' ou date -> '26/11/2026'"""
    if not v:
        return ""
    if isinstance(v, (date, datetime)):
        return v.strftime("%d/%m/%Y")
    s = str(v)
    try:
        return datetime.strptime(s[:10], "%Y-%m-%d").strftime("%d/%m/%Y")
    except ValueError:
        return s


def data_hora_br(v) -> str:
    if not v:
        return ""
    s = str(v)
    try:
        return datetime.strptime(s[:19], "%Y-%m-%d %H:%M:%S").strftime("%d/%m/%Y %H:%M")
    except ValueError:
        return s


def ler_data_br(texto: str):
    """'26/11/2026', '26112026' ou '2026-11-26' -> '2026-11-26' (ou None)."""
    t = (texto or "").strip()
    if not t:
        return None
    for fmt in ("%d/%m/%Y", "%d/%m/%y", "%Y-%m-%d", "%d%m%Y", "%d-%m-%Y", "%d.%m.%Y"):
        try:
            return datetime.strptime(t, fmt).strftime("%Y-%m-%d")
        except ValueError:
            pass
    return None


def numero_br(v, casas=2) -> str:
    """6.6666 -> '6,67' ; 5.0 -> '5'"""
    if v is None:
        return ""
    v = round(float(v), casas)
    if v == int(v):
        return f"{int(v):,}".replace(",", ".")
    txt = f"{v:,.{casas}f}".rstrip("0").rstrip(".")
    return txt.replace(",", "X").replace(".", ",").replace("X", ".")


templates.env.filters["data_br"] = data_br
templates.env.filters["data_hora_br"] = data_hora_br
templates.env.filters["numero_br"] = numero_br


# ------------------------------------------------------------------ senhas

def hash_senha(senha: str) -> str:
    sal = secrets.token_hex(16)
    h = hashlib.pbkdf2_hmac("sha256", senha.encode(), bytes.fromhex(sal), 200_000).hex()
    return f"pbkdf2${sal}${h}"


def conferir_senha(senha: str, guardado: str) -> bool:
    try:
        _, sal, h = guardado.split("$")
    except ValueError:
        return False
    novo = hashlib.pbkdf2_hmac("sha256", senha.encode(), bytes.fromhex(sal), 200_000).hex()
    return hmac.compare_digest(novo, h)


# ------------------------------------------------------------------ login e permissões

class PrecisaLogin(Exception):
    pass


class SemPermissao(Exception):
    pass


def usuario_atual(request: Request):
    uid = request.session.get("uid")
    if not uid:
        return None
    u = db.um("SELECT * FROM usuarios WHERE id = ? AND ativo = 1", (uid,))
    if not u:
        request.session.clear()
        return None
    u = dict(u)
    u["lista_modulos"] = [m for m in (u["modulos"] or "").split(",") if m]
    return u


def pode(u, modulo) -> bool:
    return bool(u) and (u["admin"] or modulo in u["lista_modulos"])


def exigir(request: Request, modulo: str | None = None, admin: bool = False):
    """Devolve o usuário logado ou interrompe com login/sem permissão."""
    u = usuario_atual(request)
    if not u:
        raise PrecisaLogin()
    if admin and not u["admin"]:
        raise SemPermissao()
    if modulo and not pode(u, modulo):
        raise SemPermissao()
    return u


def registrar(u, modulo, acao, detalhe=""):
    db.executar("INSERT INTO log(quando, usuario_id, usuario_nome, modulo, acao, detalhe) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (agora_txt(), u["id"] if u else None, u["nome"] if u else None,
                 modulo, acao, detalhe))


# ------------------------------------------------------------------ mensagens e páginas

def avisar(request: Request, texto: str, tipo: str = "ok"):
    """Mensagem grande no topo da próxima página. tipo: ok | erro | info"""
    lista = request.session.get("avisos", [])
    lista.append({"texto": texto, "tipo": tipo})
    request.session["avisos"] = lista


def pagina(request: Request, modelo: str, **ctx):
    u = ctx.pop("usuario", None) or usuario_atual(request)
    avisos = request.session.pop("avisos", [])
    ctx.update({
        "request": request,
        "usuario": u,
        "avisos": avisos,
        "escola": db.get_config("escola_nome", "Escola"),
        "modulos": [m for m in MODULOS if pode(u, m["chave"])] if u else [],
        "pode": lambda m: pode(u, m),
        "hoje": hoje(),
    })
    return templates.TemplateResponse(request, modelo, ctx)
