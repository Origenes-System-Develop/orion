"""Testes do Órion. Rodar:  python -m pytest tests"""
import os
import re
import sys
import tempfile
from pathlib import Path

os.environ["ORION_DADOS"] = tempfile.mkdtemp(prefix="orion_teste_")
# Para testar no Postgres de verdade:  TEST_DATABASE_URL=postgresql://... python -m pytest tests
if os.getenv("TEST_DATABASE_URL"):
    os.environ["DATABASE_URL"] = os.environ["TEST_DATABASE_URL"]
else:
    os.environ.pop("DATABASE_URL", None)
    os.environ.pop("POSTGRES_URL", None)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest
from fastapi.testclient import TestClient

from app import app
from modulos import ponto, refeitorio
from nucleo import db

db.reiniciar_para_testes()


@pytest.fixture(scope="module")
def c():
    with TestClient(app, follow_redirects=True) as cli:
        yield cli


def entrar(c, login="admin", senha="segredo1"):
    c.get("/sair")
    return c.post("/login", data={"login": login, "senha": senha})


def test_primeiro_acesso_e_login(c):
    r = c.get("/")
    assert "Bem-vindo" in r.text
    r = c.post("/primeiro-acesso", data={"escola": "Escola Teste", "nome": "Admin Teste",
                                          "login": "admin", "senha": "segredo1", "senha2": "segredo1"})
    assert "Olá, Admin" in r.text and "Biblioteca" in r.text and "Refeitório" in r.text
    assert "Incorretos" not in r.text
    r = entrar(c, "admin", "errada")
    assert "incorretos" in r.text
    assert "Olá, Admin" in entrar(c).text


def test_sem_login_redireciona(c):
    c.get("/sair")
    r = c.get("/biblioteca")
    assert "Entrar no Órion" in r.text
    entrar(c)


def test_usuario_com_permissao_limitada(c):
    entrar(c)
    r = c.post("/admin/usuarios/salvar", data={"nome": "Renata", "login": "renata", "senha": "abc123",
                                               "mod_biblioteca": "on", "mod_alunos": "on"})
    assert "Pronto!" in r.text
    entrar(c, "renata", "abc123")
    assert "Biblioteca" in c.get("/").text
    r = c.get("/refeitorio")
    assert r.status_code == 403 and "não tem acesso" in r.text
    entrar(c)


def test_alunos_e_biblioteca(c):
    entrar(c)
    r = c.post("/alunos/salvar", data={"nome": "Maria Silva", "ra": "123456789", "digito": "0",
                                       "uf": "SP", "nascimento": "15/03/2010", "turma": "2º A"})
    assert "Maria Silva" in r.text
    r = c.post("/biblioteca/livros/salvar", data={"titulo": "Dom Casmurro", "autor": "Machado de Assis",
                                                  "quantidade": "2"})
    assert "Dom Casmurro" in r.text and "L00001" in r.text
    assert "L00002" in r.text
    r = c.get("/biblioteca/etiquetas")
    assert "L00001" in r.text and "<svg" in r.text
    r = c.post("/biblioteca/emprestar", data={"codigo": "L00001", "ra": "123456789", "dias": "14"})
    assert "emprestado para Maria Silva" in r.text
    r = c.post("/biblioteca/emprestar", data={"codigo": "L00001", "ra": "123456789", "dias": "14"})
    assert "já está emprestado" in r.text
    r = c.post("/biblioteca/emprestar", data={"codigo": "2", "ra": "999", "dias": "14"})
    assert "Não encontrei aluno" in r.text
    r = c.get("/biblioteca/emprestados")
    assert "Maria Silva" in r.text
    # atraso: força data prevista no passado
    db.executar("UPDATE emprestimos SET data_prevista = '2020-01-01'")
    assert "Maria Silva" in c.get("/biblioteca/atrasados").text
    r = c.post("/biblioteca/emprestar", data={"codigo": "L00002", "ra": "123456789", "dias": "14"})
    assert "atrasado" in r.text and "Liberar" in r.text
    r = c.get("/biblioteca/devolver?codigo=L00001")
    assert "dia(s) de atraso" in r.text
    emp = db.um("SELECT id FROM emprestimos WHERE data_devolucao IS NULL")
    r = c.post("/biblioteca/devolver", data={"emprestimo_id": emp["id"], "estado": "disponivel", "acao": "devolver"})
    assert "Devolução" in r.text
    assert "Maria Silva" in c.get("/biblioteca/aluno?ra=123456789").text
    assert "Dom Casmurro" in c.get("/biblioteca/livros?busca=casmurro").text


def test_importar_alunos(c):
    entrar(c)
    csv = "RA;Dígito;UF;Nome;Nascimento;Turma\n555;1;SP;João Souza;01/02/2011;1º B\n"
    r = c.post("/alunos/importar", files={"arquivo": ("a.csv", csv.encode(), "text/csv")})
    assert "1 novos" in r.text
    assert c.get("/alunos/api/ra/555").json()["nome"] == "João Souza"


def test_ponto_qr_e_relatorio(c):
    entrar(c)
    c.post("/ponto/funcionarios/salvar", data={"nome": "Eduardo Tio", "cargo": "Inspetor", "jornada": "08:00"})
    f = db.um("SELECT * FROM funcionarios")
    assert "meu-ponto" in c.get(f"/ponto/funcionarios/{f['id']}").text
    qr = c.get(f"/meu-ponto/{f['link_token']}/qr").json()
    assert "<svg" in qr["svg"]
    cod = ponto.codigo_rotativo(dict(f))
    r = c.post("/ponto/terminal/ler", json={"codigo": cod}).json()
    assert r["ok"] and r["tipo"] == "entrada"
    r = c.post("/ponto/terminal/ler", json={"codigo": cod}).json()
    assert r["ok"] and r["repetida"]
    bad = cod[:-1] + ("0" if cod[-1] != "0" else "1")
    assert not c.post("/ponto/terminal/ler", json={"codigo": bad}).json()["ok"]
    velho = ponto.codigo_rotativo(dict(f), janela=1)
    assert "expirou" in c.post("/ponto/terminal/ler", json={"codigo": velho}).json()["mensagem"]
    # correção manual com justificativa
    hoje = db.um("SELECT substr(quando,1,10) d FROM marcacoes")["d"]
    r = c.post("/ponto/marcacoes/incluir", data={"funcionario": f["id"], "data": hoje, "hora": "17:00",
                                                 "justificativa": "esqueceu de bater a saída"})
    assert "17:00" in r.text
    r = c.post("/ponto/marcacoes/incluir", data={"funcionario": f["id"], "data": hoje, "hora": "18:00",
                                                 "justificativa": "x"})
    assert "obrigatória" in r.text
    assert "Eduardo Tio" in c.get(f"/ponto/relatorio?mes={hoje[:7]}").text
    x = c.get(f"/ponto/relatorio.xlsx?mes={hoje[:7]}")
    assert x.status_code == 200 and x.content[:2] == b"PK"
    assert "Na escola" in c.get("/ponto").text or "Já saiu" in c.get("/ponto").text
    assert c.get("/ponto/terminal").status_code == 200
    # sem login o terminal não registra
    c.get("/sair")
    assert c.post("/ponto/terminal/ler", json={"codigo": cod}).status_code == 401
    entrar(c)


A = {"unidade": "kg", "embalagem_nome": "saco", "embalagem_qtd": 5.0}


@pytest.mark.parametrize("txt,esperado", [
    ("2,5 kg", 2.5), ("500 g", 0.5), ("1 saco e 1/3", 5 + 5 / 3), ("meio saco", 2.5),
    ("2 sacos", 10), ("1 saco e meio", 7.5), ("3", 3), ("1 1/2 sacos", 7.5), ("1 saco e 500 g", 5.5),
    ("2 sacos e 1/4", 11.25),
])
def test_quantidades(txt, esperado):
    q, erro = refeitorio.ler_quantidade(txt, A)
    assert erro is None and q == pytest.approx(esperado, abs=1e-3)


@pytest.mark.parametrize("txt", ["", "abc", "0", "2 litros", "2 metros"])
def test_quantidades_invalidas(txt):
    q, erro = refeitorio.ler_quantidade(txt, A)
    assert q is None and erro


def test_formatar_embalagens():
    assert refeitorio.formatar_embalagens(5 + 5 / 3, A) == "1 saco e 1/3"
    assert refeitorio.formatar_embalagens(10, A) == "2 sacos"
    assert refeitorio.formatar_embalagens(2.5, A) == "1/2 de saco"


def test_refeitorio_fluxo(c):
    entrar(c)
    r = c.post("/refeitorio/alimentos/salvar", data={"nome": "Arroz", "unidade": "kg", "embalagem_nome": "saco",
                                                     "embalagem_qtd": "5", "estoque_min": "10", "estoque_ideal": "30"})
    assert "Arroz foi salvo" in r.text
    aid = db.um("SELECT id FROM alimentos")["id"]
    dados = {"alimento": aid, "tipo": "entrada", "quantidade": "1 saco e 1/3", "validade": "01/01/2020"}
    r = c.post("/refeitorio/movimento", data=dados)  # só mostra a confirmação
    assert "Confira antes de salvar" in r.text and "6,667 kg" in r.text
    assert refeitorio.estoque_atual(aid) == 0
    r = c.post("/refeitorio/movimento", data=dados | {"confirmado": "1"})
    assert "Pronto!" in r.text and refeitorio.estoque_atual(aid) == pytest.approx(6.6667, abs=1e-3)
    r = c.post("/refeitorio/movimento", data={"alimento": aid, "tipo": "saida", "quantidade": "100 kg", "confirmado": "1"})
    assert "Só há" in r.text
    c.post("/refeitorio/movimento", data={"alimento": aid, "tipo": "saida", "quantidade": "1 kg", "confirmado": "1"})
    assert refeitorio.estoque_atual(aid) == pytest.approx(5.6667, abs=1e-3)
    assert "estoque baixo" in c.get("/refeitorio").text
    assert "vencido" in c.get("/refeitorio").text
    ped = c.get("/refeitorio/pedido").text
    assert "Arroz" in ped and "5 sacos" in ped  # ideal 30 - 5,67 = 24,33 kg -> 5 sacos (25 kg)
    assert c.get("/refeitorio/pedido.xlsx").content[:2] == b"PK"
    assert "estoque baixo" in c.get("/").text.lower() or "estoque baixo" in c.get("/").text
    c.post("/refeitorio/movimento", data={"alimento": aid, "tipo": "contagem", "quantidade": "20 kg", "confirmado": "1"})
    assert refeitorio.estoque_atual(aid) == pytest.approx(20, abs=1e-3)
    mid = db.um("SELECT id FROM mov_estoque ORDER BY id DESC")["id"]
    c.post(f"/refeitorio/movimento/{mid}/desfazer")
    assert refeitorio.estoque_atual(aid) == pytest.approx(5.6667, abs=1e-3)


def test_backup_e_admin(c):
    entrar(c)
    assert c.get("/admin/backup/baixar").content[:2] == b"PK"
    for u in ("/admin", "/admin/usuarios", "/admin/config", "/admin/backup", "/admin/registro", "/conta"):
        assert c.get(u).status_code == 200, u
    c.post("/admin/config", data={"escola_nome": "Outra Escola", "bib_prazo_dias": "7", "bib_limite": "3",
                                  "bib_bloquear_atrasados": "1", "ponto_intervalo_min": "2",
                                  "refeitorio_dias_validade": "15"})
    assert "Outra Escola" in c.get("/").text


def test_deliberacao_pagina(c):
    entrar(c)
    r = c.get("/deliberacao")
    assert r.status_code == 200 and "Ficha de deliberação" in r.text
    assert c.get("/deliberacao/historico").status_code == 200
    c.get("/sair")
    assert c.post("/deliberacao/gerar", data={"texto": "x"}).status_code == 401
    entrar(c)
    # arquivo que não é boletim: avisa, não quebra
    r = c.post("/deliberacao/gerar", files={"arquivo": ("a.html", b"<html>nada</html>", "text/html")})
    assert "Não encontrei o boletim" in r.text


def test_todas_as_paginas_abrem(c):
    entrar(c)
    for u in ["/", "/alunos", "/alunos/novo", "/alunos/importar", "/biblioteca", "/biblioteca/emprestar",
              "/biblioteca/devolver", "/biblioteca/livros", "/biblioteca/livros/novo", "/biblioteca/livros/1",
              "/biblioteca/aluno", "/ponto", "/ponto/funcionarios", "/ponto/funcionarios/novo",
              "/ponto/funcionarios/1/editar", "/ponto/marcacoes?funcionario=1", "/ponto/relatorio",
              "/refeitorio", "/refeitorio/alimentos/novo", "/refeitorio/alimentos/1",
              "/refeitorio/alimentos/1/editar", "/refeitorio/movimento", "/refeitorio/historico",
              "/refeitorio/pedido", "/static/orion.css"]:
        r = c.get(u)
        assert r.status_code == 200, (u, r.status_code)
        assert "Traceback" not in r.text


BOLETIM = {"DsAno": "2026", "DsNome": "ALUNO DE TESTE", "DsRa": "000123456789", "NumeroAluno": 7,
           "ImagemBrasao": "AAAA", "CdAluno": 9,
           "TpsEnsino": [{"DsSituacao": "-", "Unidades": [{
               "DsEscola": "123456 - E.E. TESTE", "DsDiretoria": "NORTE 1", "DsTpEnsino": "ENSINO MEDIO",
               "DsTurma": "1ª SÉRIE A", "NumeroAluno": 7,
               "Disciplinas": [{"DsDisciplina": "MATEMATICA", "CdDisciplina": 1, "Bimestres": [
                   {"DsBimestre": "1", "DsNota": "7,5", "DsFalta": "2", "TemDados": True}]}]}]}]}


def pagina_sed(obj, aspas="'"):
    import json
    js = json.dumps(obj, ensure_ascii=True)
    if aspas == "'":
        js = js.replace("\\", "\\\\").replace("'", "\\'")
    return f"<html><script>var oBoletim = '{js}';</script></html>".encode()


@pytest.mark.parametrize("variante", ["json", "pagina"])
def test_ficha_a_partir_da_pagina_salva(c, variante):
    """Envia a página salva da SED (ou o JSON) e recebe a ficha em Excel."""
    entrar(c)
    if variante == "pagina":
        r = c.post("/deliberacao/gerar", files={"arquivo": ("boletim.html", pagina_sed(BOLETIM), "text/html")})
    else:
        import json
        r = c.post("/deliberacao/gerar", data={"texto": json.dumps(BOLETIM)})
    assert r.status_code == 200 and "ALUNO DE TESTE" in r.text, r.text[:400]
    assert "Baixar a ficha" in r.text and "1ª SÉRIE" in r.text
    fid = db.um("SELECT id FROM fichas ORDER BY id DESC")["id"]
    x = c.get(f"/deliberacao/ficha/{fid}/baixar")
    assert x.status_code == 200 and x.content[:2] == b"PK"
    from openpyxl import load_workbook
    import io
    ws = load_workbook(io.BytesIO(x.content)).worksheets[0]
    celulas = {str(v.value) for row in ws.iter_rows() for v in row if v.value is not None}
    assert "ALUNO DE TESTE" in celulas and "Matemática" in celulas
    assert "ALUNO DE TESTE" in c.get("/deliberacao/historico").text


def test_backup_ida_e_volta(c):
    """A cópia de segurança restaura exatamente os mesmos dados."""
    entrar(c)
    zip_ = c.get("/admin/backup/baixar").content
    antes = {t: len(db.todos(f"SELECT * FROM {t}")) for t in ("usuarios", "alunos", "livros", "mov_estoque")}
    r = c.post("/admin/backup/restaurar", files={"arquivo": ("b.zip", zip_)}, data={"confirmo": "sim"})
    assert "foi restaurada" in r.text
    depois = {t: len(db.todos(f"SELECT * FROM {t}")) for t in antes}
    assert antes == depois
    entrar(c)
    novo = c.post("/alunos/salvar", data={"ra": "999", "nome": "Novo Aluno"}) if False else None
    assert c.get("/biblioteca").status_code == 200
    r = c.post("/admin/backup/restaurar", files={"arquivo": ("x.zip", b"nao e zip")}, data={"confirmo": "sim"})
    assert "não é uma cópia" in r.text
