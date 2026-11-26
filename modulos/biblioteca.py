"""Biblioteca: livros, exemplares (etiquetas), empréstimos, devoluções e atrasos."""

from datetime import date, timedelta

from fastapi import APIRouter, Form, Request
from fastapi.responses import RedirectResponse

from modulos.alunos import buscar_por_ra, separar_ra
from nucleo import db
from nucleo.qr import qr_svg
from nucleo.web import agora_txt, avisar, data_br, exigir, hoje, pagina, registrar

rota = APIRouter(prefix="/biblioteca")

ESTADOS = {"disponivel": "Na estante", "emprestado": "Emprestado",
           "perdido": "Perdido", "danificado": "Danificado"}


def ir(url):
    return RedirectResponse(url, status_code=303)


def cfg_int(chave, padrao):
    try:
        return int(db.get_config(chave, padrao))
    except ValueError:
        return padrao


def novo_codigo(c):
    n = c.execute("SELECT COALESCE(MAX(id), 0) + 1 AS n FROM exemplares").fetchone()["n"]
    while True:
        cod = f"L{n:05d}"
        if not c.execute("SELECT 1 FROM exemplares WHERE codigo = ?", (cod,)).fetchone():
            return cod
        n += 1


def achar_exemplar(codigo):
    cod = (codigo or "").strip().upper()
    if cod.isdigit():  # aceita "12" no lugar de "L00012"
        cod = f"L{int(cod):05d}"
    return db.um("SELECT e.*, l.titulo, l.autor FROM exemplares e JOIN livros l ON l.id = e.livro_id "
                 "WHERE e.codigo = ?", (cod,))


def emprestimo_aberto(exemplar_id):
    return db.um("SELECT emp.*, a.nome, a.turma, a.ra FROM emprestimos emp "
                 "JOIN alunos a ON a.id = emp.aluno_id "
                 "WHERE emp.exemplar_id = ? AND emp.data_devolucao IS NULL", (exemplar_id,))


# ------------------------------------------------------------------ início

@rota.get("")
def inicio(request: Request):
    u = exigir(request, "biblioteca")
    n = {
        "livros": db.um("SELECT COUNT(*) n FROM livros")["n"],
        "exemplares": db.um("SELECT COUNT(*) n FROM exemplares WHERE estado != 'perdido'")["n"],
        "emprestados": db.um("SELECT COUNT(*) n FROM emprestimos WHERE data_devolucao IS NULL")["n"],
        "atrasados": db.um("SELECT COUNT(*) n FROM emprestimos WHERE data_devolucao IS NULL "
                           "AND data_prevista < ?", (hoje().isoformat(),))["n"],
    }
    return pagina(request, "biblioteca/inicio.html", usuario=u, n=n)


# ------------------------------------------------------------------ emprestar

@rota.get("/emprestar")
def emprestar(request: Request, codigo: str = "", ra: str = ""):
    u = exigir(request, "biblioteca")
    return pagina(request, "biblioteca/emprestar.html", usuario=u, codigo=codigo, ra=ra,
                  prazo=cfg_int("bib_prazo_dias", 14))


@rota.post("/emprestar")
def emprestar_salvar(request: Request, codigo: str = Form(...), ra: str = Form(...),
                     dias: int = Form(14), liberar: str = Form("")):
    u = exigir(request, "biblioteca")
    volta = f"/biblioteca/emprestar?codigo={codigo}&ra={ra}"
    ex = achar_exemplar(codigo)
    if not ex:
        avisar(request, f"Não existe livro com o código “{codigo}”. Confira a etiqueta.", "erro")
        return ir(volta)
    ra_n, _ = separar_ra(ra)
    aluno = buscar_por_ra(ra_n)
    if not aluno or not aluno["ativo"]:
        avisar(request, f"Não encontrei aluno com o RA “{ra}”. Cadastre o aluno em "
                        "Alunos primeiro.", "erro")
        return ir(volta)
    if ex["estado"] == "emprestado":
        atual = emprestimo_aberto(ex["id"])
        quem = f" com {atual['nome']}" if atual else ""
        avisar(request, f"Este exemplar já está emprestado{quem}. Registre a devolução antes.",
               "erro")
        return ir(volta)
    if ex["estado"] in ("perdido", "danificado"):
        avisar(request, f"Este exemplar está marcado como {ESTADOS[ex['estado']].lower()}.", "erro")
        return ir(volta)
    abertos = db.todos("SELECT data_prevista FROM emprestimos WHERE aluno_id = ? "
                       "AND data_devolucao IS NULL", (aluno["id"],))
    limite = cfg_int("bib_limite", 2)
    atrasado = any(r["data_prevista"] < hoje().isoformat() for r in abertos)
    if not liberar:
        if len(abertos) >= limite:
            avisar(request, f"{aluno['nome']} já está com {len(abertos)} livro(s), que é o "
                            f"limite. Para emprestar mesmo assim, marque “Liberar”.", "erro")
            return pagina(request, "biblioteca/emprestar.html", usuario=u, codigo=codigo,
                          ra=ra, prazo=dias, pedir_liberacao=True)
        if atrasado and cfg_int("bib_bloquear_atrasados", 1):
            avisar(request, f"{aluno['nome']} está com livro atrasado. Para emprestar mesmo "
                            "assim, marque “Liberar”.", "erro")
            return pagina(request, "biblioteca/emprestar.html", usuario=u, codigo=codigo,
                          ra=ra, prazo=dias, pedir_liberacao=True)
    dias = max(1, min(int(dias or 14), 120))
    prevista = hoje() + timedelta(days=dias)
    with db.conectar() as c:
        c.execute("INSERT INTO emprestimos(exemplar_id, aluno_id, data_emprestimo, data_prevista, "
                  "usuario_id, obs) VALUES (?,?,?,?,?,?)",
                  (ex["id"], aluno["id"], agora_txt(), prevista.isoformat(), u["id"],
                   "liberado acima do limite/atraso" if liberar else None))
        c.execute("UPDATE exemplares SET estado = 'emprestado' WHERE id = ?", (ex["id"],))
    registrar(u, "biblioteca", "emprestou", f"{ex['codigo']} {ex['titulo']} → {aluno['nome']}")
    avisar(request, f"Pronto! “{ex['titulo']}” emprestado para {aluno['nome']}. "
                    f"Devolver até {data_br(prevista)}.")
    return ir("/biblioteca/emprestar")


# ------------------------------------------------------------------ devolver / renovar

@rota.get("/devolver")
def devolver(request: Request, codigo: str = ""):
    u = exigir(request, "biblioteca")
    ex = emp = None
    if codigo:
        ex = achar_exemplar(codigo)
        if not ex:
            avisar(request, f"Não existe livro com o código “{codigo}”.", "erro")
            return ir("/biblioteca/devolver")
        emp = emprestimo_aberto(ex["id"])
        if not emp:
            avisar(request, f"“{ex['titulo']}” ({ex['codigo']}) não está emprestado.", "info")
            return ir("/biblioteca/devolver")
    return pagina(request, "biblioteca/devolver.html", usuario=u, ex=ex, emp=emp,
                  prazo=cfg_int("bib_prazo_dias", 14), atraso=dias_atraso(emp) if emp else 0)


def dias_atraso(emp):
    prevista = date.fromisoformat(emp["data_prevista"])
    return max(0, (hoje() - prevista).days)


@rota.post("/devolver")
def devolver_salvar(request: Request, emprestimo_id: int = Form(...), estado: str = Form("disponivel"),
                    acao: str = Form("devolver")):
    u = exigir(request, "biblioteca")
    emp = db.um("SELECT emp.*, a.nome, e.codigo, l.titulo FROM emprestimos emp "
                "JOIN alunos a ON a.id = emp.aluno_id JOIN exemplares e ON e.id = emp.exemplar_id "
                "JOIN livros l ON l.id = e.livro_id WHERE emp.id = ? AND emp.data_devolucao IS NULL",
                (emprestimo_id,))
    if not emp:
        avisar(request, "Este empréstimo já foi encerrado.", "info")
        return ir("/biblioteca/devolver")
    if acao == "renovar":
        dias = cfg_int("bib_prazo_dias", 14)
        nova = hoje() + timedelta(days=dias)
        db.executar("UPDATE emprestimos SET data_prevista = ?, renovacoes = renovacoes + 1 "
                    "WHERE id = ?", (nova.isoformat(), emprestimo_id))
        registrar(u, "biblioteca", "renovou", f"{emp['codigo']} {emp['titulo']} ({emp['nome']})")
        avisar(request, f"Pronto! Empréstimo renovado. {emp['nome']} deve devolver até "
                        f"{data_br(nova)}.")
        return ir("/biblioteca/devolver")
    if estado not in ESTADOS or estado == "emprestado":
        estado = "disponivel"
    with db.conectar() as c:
        c.execute("UPDATE emprestimos SET data_devolucao = ? WHERE id = ?", (agora_txt(), emprestimo_id))
        c.execute("UPDATE exemplares SET estado = ? WHERE id = ?", (estado, emp["exemplar_id"]))
    registrar(u, "biblioteca", "recebeu devolução",
              f"{emp['codigo']} {emp['titulo']} ({emp['nome']})" +
              ("" if estado == "disponivel" else f" — {ESTADOS[estado]}"))
    extra = "" if estado == "disponivel" else f" O exemplar foi marcado como {ESTADOS[estado].lower()}."
    avisar(request, f"Pronto! Devolução de “{emp['titulo']}” registrada.{extra}")
    return ir("/biblioteca/devolver")


# ------------------------------------------------------------------ atrasados e emprestados

@rota.get("/emprestados")
def emprestados(request: Request, so_atrasados: int = 0):
    u = exigir(request, "biblioteca")
    sql = ("SELECT emp.*, a.nome, a.turma, a.ra, e.codigo, l.titulo FROM emprestimos emp "
           "JOIN alunos a ON a.id = emp.aluno_id JOIN exemplares e ON e.id = emp.exemplar_id "
           "JOIN livros l ON l.id = e.livro_id WHERE emp.data_devolucao IS NULL ")
    p = []
    if so_atrasados:
        sql += "AND emp.data_prevista < ? "
        p.append(hoje().isoformat())
    lista = [dict(r) | {"atraso": dias_atraso(r)}
             for r in db.todos(sql + "ORDER BY emp.data_prevista, a.turma, a.nome", p)]
    return pagina(request, "biblioteca/emprestados.html", usuario=u, lista=lista,
                  so_atrasados=so_atrasados)


@rota.get("/atrasados")
def atrasados(request: Request):
    return emprestados(request, so_atrasados=1)


# ------------------------------------------------------------------ livros

@rota.get("/livros")
def livros(request: Request, busca: str = ""):
    u = exigir(request, "biblioteca")
    sql = ("SELECT l.*, COUNT(e.id) total, "
           "SUM(CASE WHEN e.estado = 'disponivel' THEN 1 ELSE 0 END) disponiveis "
           "FROM livros l LEFT JOIN exemplares e ON e.livro_id = l.id ")
    p = []
    if busca:
        ex = achar_exemplar(busca)
        if ex:
            return ir(f"/biblioteca/livros/{ex['livro_id']}")
        t = f"%{busca}%"
        sql += "WHERE l.titulo LIKE ? OR l.autor LIKE ? OR l.assunto LIKE ? OR l.isbn = ? "
        p = [t, t, t, busca.strip()]
    lista = db.todos(sql + "GROUP BY l.id ORDER BY l.titulo LIMIT 500", p)
    return pagina(request, "biblioteca/livros.html", usuario=u, lista=lista, busca=busca)


@rota.get("/livros/novo")
def livro_novo(request: Request):
    u = exigir(request, "biblioteca")
    return pagina(request, "biblioteca/livro_form.html", usuario=u, item=None)


@rota.get("/livros/{lid}/editar")
def livro_editar(request: Request, lid: int):
    u = exigir(request, "biblioteca")
    item = db.um("SELECT * FROM livros WHERE id = ?", (lid,))
    return pagina(request, "biblioteca/livro_form.html", usuario=u, item=item)


@rota.post("/livros/salvar")
async def livro_salvar(request: Request):
    u = exigir(request, "biblioteca")
    f = await request.form()
    lid = int(f.get("id") or 0)
    titulo = (f.get("titulo") or "").strip()
    if not titulo:
        avisar(request, "Preencha o título do livro.", "erro")
        return ir(f"/biblioteca/livros/{lid}/editar" if lid else "/biblioteca/livros/novo")
    campos = [(f.get(k) or "").strip() for k in ("autor", "editora", "ano", "assunto", "isbn")]
    if lid:
        db.executar("UPDATE livros SET titulo=?, autor=?, editora=?, ano=?, assunto=?, isbn=? "
                    "WHERE id=?", [titulo] + campos + [lid])
        avisar(request, f"Pronto! “{titulo}” foi salvo.")
    else:
        try:
            qtd = max(1, min(int(f.get("quantidade") or 1), 200))
        except ValueError:
            qtd = 1
        with db.conectar() as c:
            lid = c.execute("INSERT INTO livros(titulo, autor, editora, ano, assunto, isbn) "
                            "VALUES (?,?,?,?,?,?)", [titulo] + campos).lastrowid
            for _ in range(qtd):
                c.execute("INSERT INTO exemplares(livro_id, codigo) VALUES (?, ?)",
                          (lid, novo_codigo(c)))
        avisar(request, f"Pronto! “{titulo}” foi cadastrado com {qtd} exemplar(es). "
                        "Imprima as etiquetas e cole nos livros.")
    registrar(u, "biblioteca", "salvou livro", titulo)
    return ir(f"/biblioteca/livros/{lid}")


@rota.get("/livros/{lid}")
def livro_ver(request: Request, lid: int):
    u = exigir(request, "biblioteca")
    livro = db.um("SELECT * FROM livros WHERE id = ?", (lid,))
    if not livro:
        return ir("/biblioteca/livros")
    exemplares = db.todos("SELECT * FROM exemplares WHERE livro_id = ? ORDER BY codigo", (lid,))
    historico = db.todos(
        "SELECT emp.*, a.nome, a.turma, e.codigo FROM emprestimos emp "
        "JOIN alunos a ON a.id = emp.aluno_id JOIN exemplares e ON e.id = emp.exemplar_id "
        "WHERE e.livro_id = ? ORDER BY emp.id DESC LIMIT 100", (lid,))
    return pagina(request, "biblioteca/livro.html", usuario=u, livro=livro, exemplares=exemplares,
                  historico=historico, estados=ESTADOS)


@rota.post("/livros/{lid}/exemplar")
def exemplar_adicionar(request: Request, lid: int, quantidade: int = Form(1)):
    u = exigir(request, "biblioteca")
    qtd = max(1, min(quantidade, 200))
    with db.conectar() as c:
        for _ in range(qtd):
            c.execute("INSERT INTO exemplares(livro_id, codigo) VALUES (?, ?)", (lid, novo_codigo(c)))
    registrar(u, "biblioteca", "adicionou exemplares", f"livro {lid}: {qtd}")
    avisar(request, f"Pronto! {qtd} exemplar(es) adicionado(s).")
    return ir(f"/biblioteca/livros/{lid}")


@rota.post("/exemplar/{eid}/estado")
def exemplar_estado(request: Request, eid: int, estado: str = Form(...)):
    u = exigir(request, "biblioteca")
    ex = db.um("SELECT * FROM exemplares WHERE id = ?", (eid,))
    if not ex or estado not in ESTADOS or estado == "emprestado":
        return ir("/biblioteca/livros")
    if ex["estado"] == "emprestado":
        avisar(request, "Este exemplar está emprestado. Registre a devolução primeiro.", "erro")
        return ir(f"/biblioteca/livros/{ex['livro_id']}")
    db.executar("UPDATE exemplares SET estado = ? WHERE id = ?", (estado, eid))
    registrar(u, "biblioteca", "mudou estado do exemplar", f"{ex['codigo']} → {ESTADOS[estado]}")
    avisar(request, f"Pronto! {ex['codigo']} agora está: {ESTADOS[estado]}.")
    return ir(f"/biblioteca/livros/{ex['livro_id']}")


@rota.get("/etiquetas")
def etiquetas(request: Request, livro: int = 0, desde: str = ""):
    """Etiquetas para imprimir: de um livro, ou a partir de um código."""
    u = exigir(request, "biblioteca")
    sql = "SELECT e.codigo, l.titulo FROM exemplares e JOIN livros l ON l.id = e.livro_id "
    p = []
    if livro:
        sql += "WHERE e.livro_id = ? "
        p.append(livro)
    elif desde:
        sql += "WHERE e.codigo >= ? "
        p.append(desde.strip().upper())
    lista = [dict(r) | {"qr": qr_svg(r["codigo"], tamanho=90)}
             for r in db.todos(sql + "ORDER BY e.codigo LIMIT 400", p)]
    return pagina(request, "biblioteca/etiquetas.html", usuario=u, lista=lista, livro=livro,
                  desde=desde)


# ------------------------------------------------------------------ alunos

@rota.get("/aluno")
def aluno(request: Request, ra: str = ""):
    u = exigir(request, "biblioteca")
    a = hist = None
    if ra:
        a = buscar_por_ra(separar_ra(ra)[0])
        if not a:
            avisar(request, f"Não encontrei aluno com o RA “{ra}”.", "erro")
        else:
            hist = [dict(r) | {"atraso": dias_atraso(r) if not r["data_devolucao"] else 0}
                    for r in db.todos(
                        "SELECT emp.*, e.codigo, l.titulo FROM emprestimos emp "
                        "JOIN exemplares e ON e.id = emp.exemplar_id JOIN livros l ON l.id = e.livro_id "
                        "WHERE emp.aluno_id = ? ORDER BY emp.data_devolucao IS NOT NULL, emp.id DESC",
                        (a["id"],))]
    return pagina(request, "biblioteca/aluno.html", usuario=u, aluno=a, hist=hist, ra=ra)
