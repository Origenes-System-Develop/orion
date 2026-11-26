"""Banco de dados do Órion.

* Na Vercel (ou onde houver DATABASE_URL / POSTGRES_URL): Postgres (ex.: Neon).
* No computador, sem nada configurado: SQLite em dados/orion.db (para testar).

O resto do sistema escreve SQL com "?" e usa só as funções abaixo; este arquivo
cuida das diferenças entre os dois bancos.
"""

import os
import re
import sqlite3
from contextlib import contextmanager
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
PASTA_DADOS = Path(os.getenv("ORION_DADOS", RAIZ / "dados"))
ARQUIVO_DB = PASTA_DADOS / "orion.db"


def url_postgres() -> str | None:
    """Endereço do Postgres (a Vercel/Neon cria DATABASE_URL ou POSTGRES_URL)."""
    for nome in ("DATABASE_URL", "POSTGRES_URL", "POSTGRES_URL_NON_POOLING"):
        v = os.getenv(nome, "").strip()
        if v.startswith(("postgres://", "postgresql://")):
            return v
    return None


def usa_postgres() -> bool:
    return url_postgres() is not None


ESQUEMA = """
CREATE TABLE IF NOT EXISTS config (
    chave TEXT PRIMARY KEY,
    valor TEXT
);

CREATE TABLE IF NOT EXISTS usuarios (
    id {PK},
    nome TEXT NOT NULL,
    login TEXT NOT NULL UNIQUE,
    senha_hash TEXT NOT NULL,
    admin INTEGER NOT NULL DEFAULT 0,
    modulos TEXT NOT NULL DEFAULT '',
    ativo INTEGER NOT NULL DEFAULT 1,
    criado_em TEXT NOT NULL DEFAULT ({AGORA})
);

CREATE TABLE IF NOT EXISTS log (
    id {PK},
    quando TEXT NOT NULL,
    usuario_id INTEGER,
    usuario_nome TEXT,
    modulo TEXT,
    acao TEXT,
    detalhe TEXT
);

CREATE TABLE IF NOT EXISTS alunos (
    id {PK},
    ra TEXT NOT NULL UNIQUE,
    digito TEXT,
    uf TEXT DEFAULT 'SP',
    nome TEXT NOT NULL,
    nascimento TEXT,          -- AAAA-MM-DD
    turma TEXT,
    ativo INTEGER NOT NULL DEFAULT 1
);

-- Ficha de deliberação
CREATE TABLE IF NOT EXISTS fichas (
    id {PK},
    quando TEXT NOT NULL,
    usuario_id INTEGER,
    usuario_nome TEXT,
    ra TEXT,
    nome_aluno TEXT,
    ano_letivo TEXT,
    turma TEXT,
    situacao TEXT,
    arquivo TEXT,
    dados TEXT                   -- boletim em JSON (a ficha é refeita a cada download)
);

-- Biblioteca
CREATE TABLE IF NOT EXISTS livros (
    id {PK},
    titulo TEXT NOT NULL,
    autor TEXT,
    editora TEXT,
    ano TEXT,
    assunto TEXT,
    isbn TEXT,
    criado_em TEXT NOT NULL DEFAULT ({AGORA})
);
CREATE TABLE IF NOT EXISTS exemplares (
    id {PK},
    livro_id INTEGER NOT NULL REFERENCES livros(id),
    codigo TEXT NOT NULL UNIQUE,
    estado TEXT NOT NULL DEFAULT 'disponivel',  -- disponivel | emprestado | perdido | danificado
    obs TEXT
);
CREATE TABLE IF NOT EXISTS emprestimos (
    id {PK},
    exemplar_id INTEGER NOT NULL REFERENCES exemplares(id),
    aluno_id INTEGER NOT NULL REFERENCES alunos(id),
    data_emprestimo TEXT NOT NULL,
    data_prevista TEXT NOT NULL,
    data_devolucao TEXT,
    renovacoes INTEGER NOT NULL DEFAULT 0,
    usuario_id INTEGER,
    obs TEXT
);
CREATE INDEX IF NOT EXISTS ix_emp_aberto ON emprestimos(data_devolucao);

-- Ponto
CREATE TABLE IF NOT EXISTS funcionarios (
    id {PK},
    nome TEXT NOT NULL,
    cargo TEXT,
    matricula TEXT,
    segredo TEXT NOT NULL,       -- gera o QR rotativo
    link_token TEXT NOT NULL UNIQUE,  -- link pessoal "Meu ponto"
    cartao_fixo INTEGER NOT NULL DEFAULT 0,
    cartao_codigo TEXT,
    jornada_min INTEGER,         -- jornada diária em minutos (opcional)
    ativo INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS marcacoes (
    id {PK},
    funcionario_id INTEGER NOT NULL REFERENCES funcionarios(id),
    quando TEXT NOT NULL,        -- AAAA-MM-DD HH:MM:SS (hora de Brasília)
    origem TEXT NOT NULL,        -- qr | cartao | manual
    anulada INTEGER NOT NULL DEFAULT 0,
    justificativa TEXT,
    usuario_id INTEGER,
    usuario_nome TEXT,
    criada_em TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_marc_func ON marcacoes(funcionario_id, quando);

-- Refeitório
CREATE TABLE IF NOT EXISTS alimentos (
    id {PK},
    nome TEXT NOT NULL,
    categoria TEXT,
    unidade TEXT NOT NULL,       -- kg | L | un
    embalagem_nome TEXT,         -- ex.: saco
    embalagem_qtd {REAL},          -- ex.: 5 (kg por saco)
    estoque_min {REAL} NOT NULL DEFAULT 0,
    estoque_ideal {REAL},
    ativo INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS mov_estoque (
    id {PK},
    alimento_id INTEGER NOT NULL REFERENCES alimentos(id),
    quando TEXT NOT NULL,
    tipo TEXT NOT NULL,          -- entrada | saida | contagem
    quantidade {REAL} NOT NULL,    -- com sinal, na unidade base
    texto TEXT,                  -- como a pessoa digitou
    validade TEXT,
    obs TEXT,
    usuario_id INTEGER,
    usuario_nome TEXT
);
CREATE INDEX IF NOT EXISTS ix_mov_alim ON mov_estoque(alimento_id);
"""




DIALETO = {
    "sqlite": {"PK": "INTEGER PRIMARY KEY", "REAL": "REAL",
               "AGORA": "datetime('now', 'localtime')"},
    "postgres": {"PK": "SERIAL PRIMARY KEY", "REAL": "DOUBLE PRECISION",
                 "AGORA": "to_char(now() AT TIME ZONE 'America/Sao_Paulo', 'YYYY-MM-DD HH24:MI:SS')"},
}


def _esquema(dialeto):
    s = ESQUEMA
    for k, v in DIALETO[dialeto].items():
        s = s.replace("{" + k + "}", v)
    return s


def _traduzir_pg(sql: str) -> str:
    sql = sql.replace("%", "%%").replace("?", "%s")
    return re.sub(r"\bLIKE\b", "ILIKE", sql)


class _Cursor:
    def __init__(self, cur, lastrowid=None):
        self._cur = cur
        self.lastrowid = lastrowid

    def fetchone(self):
        return self._cur.fetchone()

    def fetchall(self):
        return self._cur.fetchall()


class _Conexao:
    """Mesma interface para SQLite e Postgres: execute(sql, params) com "?"."""

    def __init__(self, con, pg):
        self.con, self.pg = con, pg

    def execute(self, sql, params=()):
        if not self.pg:
            cur = self.con.execute(sql, tuple(params))
            return _Cursor(cur, cur.lastrowid)
        sql = _traduzir_pg(sql)
        quer_id = (re.match(r"\s*INSERT\s+INTO\s+(?!config\b)", sql, re.I)
                   and "RETURNING" not in sql.upper())
        if quer_id:
            sql += " RETURNING id"
        cur = self.con.execute(sql, tuple(params))
        novo = cur.fetchone()["id"] if quer_id else None
        return _Cursor(cur, novo)


_preparado = False


def _abrir():
    if usa_postgres():
        import psycopg
        from psycopg.rows import dict_row
        con = psycopg.connect(url_postgres(), row_factory=dict_row, connect_timeout=15,
                              prepare_threshold=None)  # compatível com o "pooler" do Neon
        return _Conexao(con, True)
    PASTA_DADOS.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(ARQUIVO_DB, timeout=15)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    return _Conexao(con, False)


def preparar():
    """Cria as tabelas que faltam (seguro de repetir)."""
    global _preparado
    c = _abrir()
    try:
        if c.pg:
            # Postgres não aceita vários comandos num só execute com parâmetros: um a um.
            # Várias cópias do Órion podem acordar juntas na Vercel: uma de cada vez cria as tabelas.
            c.con.execute("SELECT pg_advisory_xact_lock(4207)")
            sem_comentarios = re.sub(r"--[^\n]*", "", _esquema("postgres"))
            for cmd in [x.strip() for x in sem_comentarios.split(";") if x.strip()]:
                c.con.execute(cmd)
        else:
            c.con.executescript(_esquema("sqlite"))
        c.con.commit()
    finally:
        c.con.close()
    _preparado = True


def garantir_preparado():
    if not _preparado:
        preparar()


@contextmanager
def conectar():
    garantir_preparado()
    c = _abrir()
    try:
        yield c
        c.con.commit()
    except Exception:
        c.con.rollback()
        raise
    finally:
        c.con.close()


def um(sql, params=()):
    with conectar() as c:
        return c.execute(sql, params).fetchone()


def todos(sql, params=()):
    with conectar() as c:
        return c.execute(sql, params).fetchall()


def executar(sql, params=()):
    with conectar() as c:
        return c.execute(sql, params).lastrowid


def get_config(chave, padrao=None):
    r = um("SELECT valor FROM config WHERE chave = ?", (chave,))
    return r["valor"] if r and r["valor"] is not None else padrao


def set_config(chave, valor):
    executar("INSERT INTO config(chave, valor) VALUES(?, ?) "
             "ON CONFLICT(chave) DO UPDATE SET valor = excluded.valor", (chave, str(valor)))


def reiniciar_para_testes():
    """Só para os testes: esvazia todas as tabelas (Postgres) ou recria o arquivo (SQLite)."""
    global _preparado
    if usa_postgres():
        c = _abrir()
        try:
            nomes = [r["tablename"] for r in c.con.execute(
                "SELECT tablename FROM pg_tables WHERE schemaname = 'public'").fetchall()]
            for n in nomes:
                c.con.execute(f'DROP TABLE IF EXISTS "{n}" CASCADE')
            c.con.commit()
        finally:
            c.con.close()
    _preparado = False
