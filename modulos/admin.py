"""Administração: pessoas que usam o sistema, configurações, backup e registro."""

from fastapi import APIRouter, File, Form, Request, UploadFile
from fastapi.responses import RedirectResponse, Response

from nucleo import backup, db
from nucleo.web import MODULOS, agora, avisar, exigir, hash_senha, pagina, registrar

rota = APIRouter(prefix="/admin")

CONFIGS = [
    ("escola_nome", "Nome da escola", "Escola", "texto"),
    ("bib_prazo_dias", "Biblioteca: prazo do empréstimo (dias)", "14", "numero"),
    ("bib_limite", "Biblioteca: quantos livros cada aluno pode ter ao mesmo tempo", "2", "numero"),
    ("bib_bloquear_atrasados", "Biblioteca: bloquear novo empréstimo de quem está com atraso (1 = sim, 0 = não)", "1", "numero"),
    ("ponto_intervalo_min", "Ponto: ignorar leitura repetida em menos de (minutos)", "2", "numero"),
    ("refeitorio_dias_validade", "Refeitório: avisar validade com quantos dias de antecedência", "15", "numero"),
]


def ir(url):
    return RedirectResponse(url, status_code=303)


@rota.get("")
def painel(request: Request):
    u = exigir(request, admin=True)
    return pagina(request, "admin/painel.html", usuario=u)


# ------------------------------------------------------------------ usuários

@rota.get("/usuarios")
def usuarios(request: Request):
    u = exigir(request, admin=True)
    lista = db.todos("SELECT * FROM usuarios ORDER BY ativo DESC, nome")
    return pagina(request, "admin/usuarios.html", usuario=u, lista=lista, todos_modulos=MODULOS)


@rota.get("/usuarios/novo")
def usuario_novo(request: Request):
    u = exigir(request, admin=True)
    return pagina(request, "admin/usuario_form.html", usuario=u, item=None, todos_modulos=MODULOS)


@rota.get("/usuarios/{uid}")
def usuario_editar(request: Request, uid: int):
    u = exigir(request, admin=True)
    item = db.um("SELECT * FROM usuarios WHERE id = ?", (uid,))
    if not item:
        return ir("/admin/usuarios")
    return pagina(request, "admin/usuario_form.html", usuario=u, item=item,
                  item_modulos=(item["modulos"] or "").split(","), todos_modulos=MODULOS)


@rota.post("/usuarios/salvar")
async def usuario_salvar(request: Request):
    u = exigir(request, admin=True)
    f = await request.form()
    uid = int(f.get("id") or 0)
    nome = (f.get("nome") or "").strip()
    login = (f.get("login") or "").strip().lower()
    senha = f.get("senha") or ""
    admin = 1 if f.get("admin") else 0
    modulos = ",".join(m["chave"] for m in MODULOS if f.get("mod_" + m["chave"]))
    volta = f"/admin/usuarios/{uid}" if uid else "/admin/usuarios/novo"
    if not nome or not login:
        avisar(request, "Preencha o nome e o usuário.", "erro")
        return ir(volta)
    if (not uid or senha) and len(senha) < 6:
        avisar(request, "A senha precisa ter pelo menos 6 caracteres.", "erro")
        return ir(volta)
    outro = db.um("SELECT id FROM usuarios WHERE login = ? AND id != ?", (login, uid))
    if outro:
        avisar(request, f"Já existe alguém com o usuário “{login}”. Escolha outro.", "erro")
        return ir(volta)
    if uid == u["id"] and not admin:
        avisar(request, "Você não pode tirar a sua própria permissão de administrador.", "erro")
        return ir(volta)
    if uid:
        db.executar("UPDATE usuarios SET nome=?, login=?, admin=?, modulos=? WHERE id=?",
                    (nome, login, admin, modulos, uid))
        if senha:
            db.executar("UPDATE usuarios SET senha_hash=? WHERE id=?", (hash_senha(senha), uid))
        registrar(u, "admin", "alterou usuário", f"{nome} ({login})" + (" + nova senha" if senha else ""))
        avisar(request, f"Pronto! Os dados de {nome} foram salvos.")
    else:
        db.executar("INSERT INTO usuarios(nome, login, senha_hash, admin, modulos) VALUES (?,?,?,?,?)",
                    (nome, login, hash_senha(senha), admin, modulos))
        registrar(u, "admin", "criou usuário", f"{nome} ({login})")
        avisar(request, f"Pronto! {nome} já pode entrar com o usuário “{login}”.")
    return ir("/admin/usuarios")


@rota.post("/usuarios/{uid}/ativo")
def usuario_ativo(request: Request, uid: int, ativo: int = Form(...)):
    u = exigir(request, admin=True)
    if uid == u["id"]:
        avisar(request, "Você não pode desativar a si mesmo.", "erro")
        return ir("/admin/usuarios")
    item = db.um("SELECT nome FROM usuarios WHERE id = ?", (uid,))
    db.executar("UPDATE usuarios SET ativo = ? WHERE id = ?", (1 if ativo else 0, uid))
    registrar(u, "admin", "ativou usuário" if ativo else "desativou usuário", item["nome"])
    avisar(request, f"Pronto! {item['nome']} foi {'reativado(a)' if ativo else 'desativado(a)'}.")
    return ir("/admin/usuarios")


# ------------------------------------------------------------------ configurações

@rota.get("/config")
def config(request: Request):
    u = exigir(request, admin=True)
    itens = [{"chave": c, "rotulo": r, "valor": db.get_config(c, p), "tipo": t}
             for c, r, p, t in CONFIGS]
    return pagina(request, "admin/config.html", usuario=u, itens=itens)


@rota.post("/config")
async def config_salvar(request: Request):
    u = exigir(request, admin=True)
    f = await request.form()
    for c, rotulo, _, tipo in CONFIGS:
        v = (f.get(c) or "").strip()
        if tipo == "numero" and not v.isdigit():
            avisar(request, f"“{rotulo}” precisa ser um número inteiro.", "erro")
            return ir("/admin/config")
        db.set_config(c, v)
    registrar(u, "admin", "alterou configurações")
    avisar(request, "Pronto! As configurações foram salvas.")
    return ir("/admin/config")


# ------------------------------------------------------------------ backup

@rota.get("/backup")
def backup_pagina(request: Request):
    u = exigir(request, admin=True)
    return pagina(request, "admin/backup.html", usuario=u)


@rota.get("/backup/baixar")
def backup_baixar(request: Request):
    u = exigir(request, admin=True)
    registrar(u, "admin", "baixou backup")
    nome = f"orion_backup_{agora():%Y-%m-%d_%H%M}.zip"
    return Response(backup.gerar_zip(), media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="{nome}"'})


@rota.post("/backup/restaurar")
async def backup_restaurar(request: Request, arquivo: UploadFile = File(...),
                           confirmo: str = Form("")):
    u = exigir(request, admin=True)
    if confirmo != "sim":
        avisar(request, "Marque a caixa de confirmação para restaurar.", "erro")
        return ir("/admin/backup")
    try:
        total = backup.restaurar(await arquivo.read(), arquivo.filename or "")
    except ValueError as e:
        avisar(request, str(e), "erro")
        return ir("/admin/backup")
    request.session.clear()
    avisar(request, f"Pronto! A cópia foi restaurada ({total} registros). Entre de novo.")
    return ir("/login")


# ------------------------------------------------------------------ registro de ações

@rota.get("/registro")
def registro(request: Request, busca: str = ""):
    u = exigir(request, admin=True)
    if busca:
        t = f"%{busca}%"
        lista = db.todos("SELECT * FROM log WHERE usuario_nome LIKE ? OR acao LIKE ? OR "
                         "detalhe LIKE ? ORDER BY id DESC LIMIT 300", (t, t, t))
    else:
        lista = db.todos("SELECT * FROM log ORDER BY id DESC LIMIT 300")
    return pagina(request, "admin/registro.html", usuario=u, lista=lista, busca=busca)
