"""Primeiro acesso, login, tela inicial e "Minha conta"."""

from fastapi import APIRouter, Form, Request
from fastapi.responses import RedirectResponse

from nucleo import db
from nucleo.web import (MODULOS, hoje, avisar, conferir_senha, exigir, hash_senha, pagina, pode,
                        registrar, usuario_atual)

rota = APIRouter()


def ir(url):
    return RedirectResponse(url, status_code=303)


def tem_usuarios():
    return db.um("SELECT 1 FROM usuarios LIMIT 1") is not None


@rota.get("/primeiro-acesso")
def primeiro_acesso(request: Request):
    if tem_usuarios():
        return ir("/login")
    return pagina(request, "primeiro_acesso.html")


@rota.post("/primeiro-acesso")
def primeiro_acesso_salvar(request: Request, escola: str = Form(""), nome: str = Form(...),
                           login: str = Form(...), senha: str = Form(...),
                           senha2: str = Form(...)):
    if tem_usuarios():
        return ir("/login")
    erro = validar_senha(senha, senha2)
    if erro or not login.strip() or not nome.strip():
        avisar(request, erro or "Preencha todos os campos.", "erro")
        return ir("/primeiro-acesso")
    if escola.strip():
        db.set_config("escola_nome", escola.strip())
    try:
        uid = db.executar("INSERT INTO usuarios(nome, login, senha_hash, admin) VALUES (?, ?, ?, 1)",
                          (nome.strip(), login.strip().lower(), hash_senha(senha)))
    except Exception:
        if tem_usuarios():  # o botão foi clicado duas vezes: a conta já foi criada
            avisar(request, "O administrador já foi criado. Entre com o usuário e a senha.")
            return ir("/login")
        raise
    request.session.clear()
    request.session["uid"] = uid
    avisar(request, "Pronto! O administrador foi criado. Agora cadastre as outras pessoas em "
                    "Administração.")
    return ir("/")


def validar_senha(senha, senha2):
    if len(senha) < 6:
        return "A senha precisa ter pelo menos 6 caracteres."
    if senha != senha2:
        return "As duas senhas digitadas não são iguais."
    return None


@rota.get("/login")
def login_pagina(request: Request):
    if not tem_usuarios():
        return ir("/primeiro-acesso")
    if usuario_atual(request):
        return ir("/")
    return pagina(request, "login.html", proximo=request.query_params.get("proximo", ""))


@rota.post("/login")
def login_entrar(request: Request, login: str = Form(...), senha: str = Form(...),
                 proximo: str = Form("")):
    u = db.um("SELECT * FROM usuarios WHERE login = ? AND ativo = 1", (login.strip().lower(),))
    if not u or not conferir_senha(senha, u["senha_hash"]):
        avisar(request, "Usuário ou senha incorretos. Confira e tente de novo.", "erro")
        return ir("/login" + (f"?proximo={proximo}" if proximo else ""))
    request.session.clear()
    request.session["uid"] = u["id"]
    registrar(dict(u), "geral", "entrou no sistema")
    # só aceita endereços internos
    destino = proximo if proximo.startswith("/") and not proximo.startswith("//") else "/"
    return ir(destino)


@rota.get("/sair")
def sair(request: Request):
    request.session.clear()
    avisar(request, "Você saiu do sistema.", "info")
    return ir("/login")


@rota.get("/")
def inicio(request: Request):
    if not tem_usuarios():
        return ir("/primeiro-acesso")
    u = exigir(request)
    # pequenos alertas na tela inicial
    alertas = []
    if pode(u, "biblioteca"):
        n = db.um("SELECT COUNT(*) n FROM emprestimos WHERE data_devolucao IS NULL "
                  "AND data_prevista < ?", (hoje().isoformat(),))["n"]
        if n:
            alertas.append({"texto": f"{n} livro(s) com devolução atrasada",
                            "url": "/biblioteca/atrasados"})
    if pode(u, "refeitorio"):
        from modulos.refeitorio import itens_em_falta
        n = len(itens_em_falta())
        if n:
            alertas.append({"texto": f"{n} alimento(s) com estoque baixo",
                            "url": "/refeitorio/pedido"})
    return pagina(request, "inicio.html", usuario=u, alertas=alertas, todos_modulos=MODULOS)


@rota.get("/conta")
def conta(request: Request):
    u = exigir(request)
    return pagina(request, "conta.html", usuario=u)


@rota.post("/conta")
def conta_salvar(request: Request, atual: str = Form(...), senha: str = Form(...),
                 senha2: str = Form(...)):
    u = exigir(request)
    if not conferir_senha(atual, u["senha_hash"]):
        avisar(request, "A senha atual está incorreta.", "erro")
        return ir("/conta")
    erro = validar_senha(senha, senha2)
    if erro:
        avisar(request, erro, "erro")
        return ir("/conta")
    db.executar("UPDATE usuarios SET senha_hash = ? WHERE id = ?", (hash_senha(senha), u["id"]))
    registrar(u, "geral", "trocou a própria senha")
    avisar(request, "Pronto! Sua senha foi trocada.")
    return ir("/")
