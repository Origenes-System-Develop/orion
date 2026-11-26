"""Cópia de segurança: um .zip com todos os dados em JSON (sem depender de disco).

Na Vercel não existe pasta permanente, então não há "cópia automática do dia":
a cópia é baixada pela pessoa responsável (e o próprio Postgres do Neon guarda
um histórico de recuperação; veja o PASSO-A-PASSO).
"""

import io
import json
import zipfile
from datetime import date, datetime

from . import db

# Ordem importa: quem é "filho" vem depois do "pai" (chaves estrangeiras).
TABELAS = ["config", "usuarios", "log", "alunos", "fichas", "livros", "exemplares",
           "emprestimos", "funcionarios", "marcacoes", "alimentos", "mov_estoque"]
OBRIGATORIAS = {"usuarios", "config", "alunos"}


def _jsonar(v):
    if isinstance(v, (date, datetime)):
        return v.isoformat(sep=" ")
    return v


def gerar_zip() -> bytes:
    dados = {}
    with db.conectar() as c:
        for t in TABELAS:
            dados[t] = [{k: _jsonar(v) for k, v in dict(r).items()}
                        for r in c.execute(f"SELECT * FROM {t}").fetchall()]
    corpo = {"orion_backup": 2, "gerado_em": datetime.now().isoformat(timespec="seconds"),
             "tabelas": dados}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("orion.json", json.dumps(corpo, ensure_ascii=False))
    return buf.getvalue()


def restaurar(conteudo: bytes, nome: str) -> int:
    """Troca TODOS os dados pelos do arquivo. Devolve quantas linhas voltaram."""
    try:
        with zipfile.ZipFile(io.BytesIO(conteudo)) as z:
            corpo = json.loads(z.read("orion.json"))
    except (zipfile.BadZipFile, KeyError, ValueError):
        raise ValueError("Este arquivo não é uma cópia de segurança do Órion.")
    tabelas = corpo.get("tabelas") if isinstance(corpo, dict) else None
    if not isinstance(tabelas, dict) or not OBRIGATORIAS <= set(tabelas):
        raise ValueError("Este arquivo não é uma cópia de segurança do Órion.")

    total = 0
    with db.conectar() as c:  # tudo numa transação: se algo falhar, nada muda
        for t in reversed(TABELAS):
            c.execute(f"DELETE FROM {t}")
        for t in TABELAS:
            linhas = tabelas.get(t) or []
            for r in linhas:
                cols = list(r)
                if not all(x.isidentifier() for x in cols):
                    raise ValueError("A cópia de segurança está danificada.")
                c.execute(f"INSERT INTO {t}({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                          [r[k] for k in cols])
                total += 1
            if c.pg and t != "config":
                c.execute(f"SELECT setval(pg_get_serial_sequence('{t}', 'id'), "
                          f"COALESCE((SELECT MAX(id) FROM {t}), 0) + 1, false)")
    return total
