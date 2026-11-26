"""Órion: sistema único da escola (Ficha de deliberação, Biblioteca, Ponto, Refeitório).

Na Vercel: este arquivo é detectado sozinho (variável `app`). Veja PASSO-A-PASSO.md.
No computador:  python app.py   (usa SQLite se não houver DATABASE_URL)
"""

import os
import secrets
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

from modulos import admin, alunos, biblioteca, geral, ponto, refeitorio
from modulos.deliberacao import rotas as deliberacao
from nucleo import db
from nucleo.web import PrecisaLogin, SemPermissao, pagina

RAIZ = Path(__file__).resolve().parent
NA_VERCEL = bool(os.getenv("VERCEL"))


def segredo_da_sessao() -> str:
    """Chave que assina o cookie de login.

    Melhor: definir ORION_SEGREDO na Vercel. Se não houver, o Órion cria uma e
    guarda no próprio banco (assim não muda entre uma visita e outra).
    """
    env = os.getenv("ORION_SEGREDO", "").strip()
    if len(env) >= 16:
        return env
    try:
        s = db.get_config("segredo_sessao")
        if not s:
            s = secrets.token_hex(32)
            db.set_config("segredo_sessao", s)
        return s
    except Exception as e:  # sem banco ainda: a tela de erro explica depois
        print("Aviso: sem banco para guardar a chave de sessão:", e)
        return secrets.token_hex(32)


app = FastAPI(title="Órion", docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(SessionMiddleware, secret_key=segredo_da_sessao(), max_age=60 * 60 * 12,
                   same_site="lax", https_only=NA_VERCEL, session_cookie="orion_sessao")

pasta_estatica = RAIZ / "public" / "static"  # na Vercel, public/ é servido direto pela CDN
if pasta_estatica.is_dir():  # na Vercel a pasta não vai junto da função; a CDN serve /static/
    app.mount("/static", StaticFiles(directory=pasta_estatica), name="static")

for r in (geral.rota, admin.rota, alunos.rota, deliberacao.rota, biblioteca.rota, ponto.rota,
          refeitorio.rota):
    app.include_router(r)


@app.exception_handler(PrecisaLogin)
async def _precisa_login(request: Request, exc):
    if request.method != "GET":
        return HTMLResponse("Sessão terminada. Entre de novo.", status_code=401)
    destino = request.url.path + ("?" + request.url.query if request.url.query else "")
    return RedirectResponse("/login?proximo=" + destino, status_code=303)


@app.exception_handler(SemPermissao)
async def _sem_permissao(request: Request, exc):
    resp = pagina(request, "sem_permissao.html")
    resp.status_code = 403
    return resp


@app.exception_handler(Exception)
async def _erro_geral(request: Request, exc):
    import traceback
    traceback.print_exc()
    return HTMLResponse(
        "<meta charset=utf-8><body style='font:20px Arial;max-width:640px;margin:3rem auto'>"
        "<h1>Ops, algo não funcionou.</h1><p>Tente de novo em alguns instantes. Se continuar, "
        "avise quem cuida do sistema (pode ser a conexão com o banco de dados).</p>"
        "<p><a href='/'>Voltar ao início</a></p>", status_code=500)


def main():
    import uvicorn
    host = os.getenv("ORION_HOST", "127.0.0.1")
    porta = int(os.getenv("ORION_PORTA", "8000"))
    print(f"\nÓrion em http://{host}:{porta}  (banco: "
          f"{'Postgres' if db.usa_postgres() else 'SQLite local em dados/'})")
    uvicorn.run(app, host=host, port=porta)


if __name__ == "__main__":
    main()
