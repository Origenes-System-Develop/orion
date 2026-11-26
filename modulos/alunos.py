"""Cadastro único de alunos (usado pela Biblioteca e pela Ficha de deliberação)."""

import csv
import io
import re
import unicodedata
from datetime import date, datetime

from fastapi import APIRouter, File, Request, UploadFile
from fastapi.responses import JSONResponse, RedirectResponse, Response
from openpyxl import Workbook, load_workbook

from nucleo import db
from nucleo.web import avisar, data_br, exigir, ler_data_br, pagina, registrar, usuario_atual, pode

rota = APIRouter(prefix="/alunos")


def ir(url):
    return RedirectResponse(url, status_code=303)


def normalizar_ra(ra) -> str:
    """'000123456789' -> '123456789'. Aceita '123.456.789-0' (o dígito é separado antes)."""
    so = re.sub(r"\D", "", str(ra or ""))
    return so.lstrip("0") or ("0" if so else "")


def separar_ra(texto):
    """'000123456789-X' ou '123456789 X' -> ('123456789', 'X'). Sem dígito -> (ra, None)."""
    t = str(texto or "").strip().upper()
    m = re.fullmatch(r"([\d.\s]+?)\s*[-/ ]\s*([0-9X])", t)
    if m:
        return normalizar_ra(m.group(1)), m.group(2)
    return normalizar_ra(t), None


def buscar_por_ra(ra):
    return db.um("SELECT * FROM alunos WHERE ra = ?", (normalizar_ra(ra),))


def _norm(s):
    s = unicodedata.normalize("NFKD", str(s or ""))
    s = "".join(c for c in s if not unicodedata.combining(c)).lower()
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


COLUNAS = {
    "ra": ["ra", "ra do aluno", "registro do aluno", "numero ra", "n ra", "nr ra"],
    "digito": ["digito", "dig", "dig ra", "digito ra", "digito do ra", "dv"],
    "uf": ["uf", "uf ra", "uf do ra"],
    "nome": ["nome", "nome do aluno", "aluno", "nome completo"],
    "nascimento": ["nascimento", "data de nascimento", "data nascimento", "dt nasc",
                   "dt nascimento", "nasc"],
    "turma": ["turma", "classe", "serie turma", "ano turma", "sala"],
}


def _ler_planilha(conteudo: bytes, nome: str):
    """Devolve lista de linhas (listas de valores)."""
    if nome.lower().endswith((".xlsx", ".xlsm")):
        wb = load_workbook(io.BytesIO(conteudo), read_only=True, data_only=True)
        ws = wb.worksheets[0]
        linhas = [list(r) for r in ws.iter_rows(values_only=True)]
        wb.close()
        return linhas
    texto = None
    for cod in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            texto = conteudo.decode(cod)
            break
        except UnicodeDecodeError:
            pass
    sep = ";" if texto.count(";") >= texto.count(",") else ","
    return list(csv.reader(io.StringIO(texto), delimiter=sep))


def importar(conteudo: bytes, nome: str):
    linhas = _ler_planilha(conteudo, nome)
    # acha a linha de cabeçalho (a primeira que tem RA e Nome)
    cab, mapa = None, {}
    for i, l in enumerate(linhas[:20]):
        nomes = [_norm(v) for v in l]
        m = {}
        for campo, opcoes in COLUNAS.items():
            for j, n in enumerate(nomes):
                if n in opcoes and campo not in m:
                    m[campo] = j
        if "ra" in m and "nome" in m:
            cab, mapa = i, m
            break
    if cab is None:
        raise ValueError("Não achei as colunas “RA” e “Nome” na planilha. "
                         "Use o modelo disponível nesta página.")
    novos = atualizados = ignorados = 0
    problemas = []

    def pega(l, campo):
        j = mapa.get(campo)
        return l[j] if j is not None and j < len(l) else None

    with db.conectar() as c:
        for n, l in enumerate(linhas[cab + 1:], start=cab + 2):
            if not any(v not in (None, "") for v in l):
                continue
            ra, dig = separar_ra(pega(l, "ra"))
            nome_aluno = str(pega(l, "nome") or "").strip()
            if not ra or not nome_aluno:
                ignorados += 1
                problemas.append(f"Linha {n}: sem RA ou sem nome")
                continue
            d = pega(l, "digito")
            if d not in (None, ""):
                dig = str(d).strip().upper()
                if dig.endswith(".0"):
                    dig = dig[:-2]
            nasc = pega(l, "nascimento")
            if isinstance(nasc, (datetime, date)):
                nasc = nasc.strftime("%Y-%m-%d")
            else:
                nasc = ler_data_br(str(nasc or ""))
            uf = str(pega(l, "uf") or "SP").strip().upper()[:2] or "SP"
            turma = str(pega(l, "turma") or "").strip()
            existe = c.execute("SELECT id FROM alunos WHERE ra = ?", (ra,)).fetchone()
            if existe:
                c.execute("UPDATE alunos SET nome=?, digito=COALESCE(?, digito), uf=?, "
                          "nascimento=COALESCE(?, nascimento), turma=COALESCE(NULLIF(?, ''), turma), "
                          "ativo=1 WHERE id=?",
                          (nome_aluno, dig, uf, nasc, turma, existe["id"]))
                atualizados += 1
            else:
                c.execute("INSERT INTO alunos(ra, digito, uf, nome, nascimento, turma) "
                          "VALUES (?,?,?,?,?,?)", (ra, dig, uf, nome_aluno, nasc, turma))
                novos += 1
    return {"novos": novos, "atualizados": atualizados, "ignorados": ignorados,
            "problemas": problemas[:20]}


# ------------------------------------------------------------------ páginas

@rota.get("")
def lista(request: Request, busca: str = "", turma: str = ""):
    u = exigir(request, "alunos")
    sql, p = "SELECT * FROM alunos WHERE ativo = 1", []
    if busca:
        sql += " AND (nome LIKE ? OR ra = ?)"
        p += [f"%{busca}%", normalizar_ra(busca)]
    if turma:
        sql += " AND turma = ?"
        p.append(turma)
    alunos = db.todos(sql + " ORDER BY turma, nome LIMIT 500", p)
    turmas = [r["turma"] for r in db.todos(
        "SELECT DISTINCT turma FROM alunos WHERE ativo = 1 AND turma != '' ORDER BY turma")]
    total = db.um("SELECT COUNT(*) n FROM alunos WHERE ativo = 1")["n"]
    return pagina(request, "alunos/lista.html", usuario=u, alunos=alunos, busca=busca,
                  turma=turma, turmas=turmas, total=total)


@rota.get("/novo")
def novo(request: Request):
    u = exigir(request, "alunos")
    return pagina(request, "alunos/form.html", usuario=u, item=None)


@rota.get("/{aid}/editar")
def editar(request: Request, aid: int):
    u = exigir(request, "alunos")
    item = db.um("SELECT * FROM alunos WHERE id = ?", (aid,))
    return pagina(request, "alunos/form.html", usuario=u, item=item)


@rota.post("/salvar")
async def salvar(request: Request):
    u = exigir(request, "alunos")
    f = await request.form()
    aid = int(f.get("id") or 0)
    ra, dig_ra = separar_ra(f.get("ra"))
    nome = (f.get("nome") or "").strip()
    dig = (f.get("digito") or dig_ra or "").strip().upper()
    nasc_txt = (f.get("nascimento") or "").strip()
    nasc = ler_data_br(nasc_txt)
    volta = f"/alunos/{aid}/editar" if aid else "/alunos/novo"
    if not ra or not nome:
        avisar(request, "Preencha o RA e o nome do aluno.", "erro")
        return ir(volta)
    if nasc_txt and not nasc:
        avisar(request, "Data de nascimento inválida. Use o formato 31/12/2010.", "erro")
        return ir(volta)
    outro = db.um("SELECT id, nome FROM alunos WHERE ra = ? AND id != ?", (ra, aid))
    if outro:
        avisar(request, f"O RA {ra} já está cadastrado para {outro['nome']}.", "erro")
        return ir(volta)
    dados = (ra, dig, (f.get("uf") or "SP").strip().upper()[:2], nome, nasc,
             (f.get("turma") or "").strip())
    if aid:
        db.executar("UPDATE alunos SET ra=?, digito=?, uf=?, nome=?, nascimento=?, turma=?, "
                    "ativo=1 WHERE id=?", dados + (aid,))
    else:
        db.executar("INSERT INTO alunos(ra, digito, uf, nome, nascimento, turma) "
                    "VALUES (?,?,?,?,?,?)", dados)
    registrar(u, "alunos", "salvou aluno", f"{nome} (RA {ra})")
    avisar(request, f"Pronto! {nome} foi salvo(a).")
    return ir("/alunos")


@rota.post("/{aid}/remover")
def remover(request: Request, aid: int):
    u = exigir(request, "alunos")
    a = db.um("SELECT * FROM alunos WHERE id = ?", (aid,))
    if a:
        aberto = db.um("SELECT 1 FROM emprestimos WHERE aluno_id = ? AND data_devolucao IS NULL",
                       (aid,))
        if aberto:
            avisar(request, f"{a['nome']} ainda está com livro da biblioteca. "
                            "Registre a devolução antes.", "erro")
            return ir("/alunos")
        # não apaga: só esconde, para manter o histórico da biblioteca
        db.executar("UPDATE alunos SET ativo = 0 WHERE id = ?", (aid,))
        registrar(u, "alunos", "removeu aluno", f"{a['nome']} (RA {a['ra']})")
        avisar(request, f"Pronto! {a['nome']} foi removido(a) da lista.")
    return ir("/alunos")


@rota.get("/importar")
def importar_pagina(request: Request):
    u = exigir(request, "alunos")
    return pagina(request, "alunos/importar.html", usuario=u, resultado=None)


@rota.post("/importar")
async def importar_enviar(request: Request, arquivo: UploadFile = File(...)):
    u = exigir(request, "alunos")
    try:
        resultado = importar(await arquivo.read(), arquivo.filename or "")
    except ValueError as e:
        avisar(request, str(e), "erro")
        return ir("/alunos/importar")
    except Exception:
        avisar(request, "Não consegui ler esse arquivo. Envie uma planilha Excel (.xlsx) "
                        "ou CSV.", "erro")
        return ir("/alunos/importar")
    registrar(u, "alunos", "importou planilha",
              f"{resultado['novos']} novos, {resultado['atualizados']} atualizados")
    return pagina(request, "alunos/importar.html", usuario=u, resultado=resultado)


@rota.get("/modelo.xlsx")
def modelo(request: Request):
    exigir(request, "alunos")
    wb = Workbook()
    ws = wb.active
    ws.title = "Alunos"
    ws.append(["RA", "Dígito", "UF", "Nome", "Nascimento", "Turma"])
    ws.append(["123456789", "0", "SP", "Maria da Silva (exemplo, apague esta linha)",
               "15/03/2010", "2º A"])
    for col, larg in zip("ABCDEF", (16, 8, 6, 40, 14, 10)):
        ws.column_dimensions[col].width = larg
    buf = io.BytesIO()
    wb.save(buf)
    return Response(buf.getvalue(),
                    media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": 'attachment; filename="modelo_alunos.xlsx"'})


@rota.get("/api/ra/{ra}")
def api_ra(request: Request, ra: str):
    """Usado pelas telas da biblioteca e da ficha para preencher dados do aluno."""
    u = usuario_atual(request)
    if not u or not any(pode(u, m) for m in ("alunos", "biblioteca", "deliberacao")):
        return JSONResponse({"erro": "sem permissão"}, status_code=403)
    ra_n, _ = separar_ra(ra)
    a = buscar_por_ra(ra_n)
    if not a:
        return {"encontrado": False}
    return {"encontrado": True, "nome": a["nome"], "digito": a["digito"] or "",
            "uf": a["uf"] or "SP", "nascimento": data_br(a["nascimento"]),
            "turma": a["turma"] or ""}
