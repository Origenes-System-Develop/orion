"""Ficha de deliberação (versão para a Vercel).

A versão local consultava a SED por um navegador invisível e resolvia o CAPTCHA.
Na Vercel isso não roda (sem navegador, sem disco, tempo curto). Agora:

  1. a pessoa consulta o boletim no site da SED, do jeito normal (ela mesma
     digita o CAPTCHA) e salva a página (Ctrl+S);
  2. envia o arquivo salvo para o Órion;
  3. o Órion lê o boletim, preenche o modelo da ficha e entrega o Excel.

O histórico guarda o boletim (JSON) e a ficha é montada de novo a cada download.
"""

import json
import re
import traceback

from fastapi import APIRouter, Form, HTTPException, Request, UploadFile, File
from fastapi.responses import RedirectResponse, Response

from nucleo import db
from nucleo.web import agora, agora_txt, avisar, exigir, pagina, registrar

from . import ficha
from .parser_boletim import extrair_boletim, montar_de_oboletim, sem_brasao

rota = APIRouter(prefix="/deliberacao")

LIMITE_BYTES = 4_000_000  # a Vercel aceita no máximo ~4,5 MB por envio
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def ir(url):
    return RedirectResponse(url, status_code=303)


def _ler_texto(dados: bytes) -> str:
    try:
        return dados.decode("utf-8")
    except UnicodeDecodeError:
        return dados.decode("latin-1", errors="replace")


@rota.get("")
def pagina_ficha(request: Request):
    u = exigir(request, "deliberacao")
    recentes = db.todos("SELECT * FROM fichas ORDER BY id DESC LIMIT 5")
    return pagina(request, "deliberacao/consulta.html", usuario=u, recentes=recentes,
                  modelo_ok=ficha.MODELO.exists())


@rota.post("/gerar")
async def gerar(request: Request, arquivo: UploadFile | None = File(None),
                texto: str = Form("")):
    u = exigir(request, "deliberacao")
    bruto = texto or ""
    if arquivo is not None and arquivo.filename:
        conteudo = await arquivo.read()
        if len(conteudo) > LIMITE_BYTES:
            avisar(request, "O arquivo é grande demais. Salve a página como “somente HTML” "
                            "e tente de novo.", "erro")
            return ir("/deliberacao")
        bruto = _ler_texto(conteudo)
    if len(bruto) > LIMITE_BYTES:
        avisar(request, "O texto enviado é grande demais.", "erro")
        return ir("/deliberacao")

    obj = extrair_boletim(bruto)
    if not obj:
        avisar(request, "Não encontrei o boletim nessa página. Confira se você salvou a página do "
                        "boletim já com o resultado aberto (veja o passo a passo abaixo) e "
                        "tente de novo.", "erro")
        return ir("/deliberacao")

    saida = montar_de_oboletim(sem_brasao(obj))
    if not saida.get("materias"):
        avisar(request, "O boletim foi lido, mas não tem nenhuma matéria. Ele pode estar vazio na SED.",
               "erro")
        return ir("/deliberacao")
    try:
        resumo = ficha.preencher(saida)
    except ficha.ErroFicha as e:
        avisar(request, f"Não consegui montar a ficha: {e}", "erro")
        return ir("/deliberacao")
    except Exception:
        traceback.print_exc()
        avisar(request, "Algo deu errado ao montar a ficha. Avise quem cuida do sistema.", "erro")
        return ir("/deliberacao")

    aluno = saida.get("aluno", {})
    fid = db.executar(
        "INSERT INTO fichas(quando, usuario_id, usuario_nome, ra, nome_aluno, ano_letivo, turma, "
        "situacao, arquivo, dados) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (agora_txt(), u["id"], u["nome"], aluno.get("ra"), aluno.get("nome"),
         saida.get("ano_letivo"), saida.get("turma") or "", resumo.get("situacao"),
         resumo["arquivo"], json.dumps(saida, ensure_ascii=False)))
    registrar(u, "deliberacao", "gerou ficha", f"{aluno.get('nome')} (RA {aluno.get('ra')})")
    return ir(f"/deliberacao/ficha/{fid}")


def _ficha(fid: int):
    f = db.um("SELECT * FROM fichas WHERE id = ?", (fid,))
    if not f:
        raise HTTPException(404, "Ficha não encontrada.")
    return f


@rota.get("/ficha/{fid}")
def ver_ficha(request: Request, fid: int):
    u = exigir(request, "deliberacao")
    f = _ficha(fid)
    dados = json.loads(f["dados"]) if f["dados"] else {}
    return pagina(request, "deliberacao/resultado.html", usuario=u, f=f, d=dados)


@rota.get("/ficha/{fid}/baixar")
def baixar(request: Request, fid: int):
    exigir(request, "deliberacao")
    f = _ficha(fid)
    if not f["dados"]:
        raise HTTPException(404, "Esta ficha é de uma versão antiga e não pode ser refeita.")
    resumo = ficha.preencher(json.loads(f["dados"]))
    nome = re.sub(r"[^A-Za-z0-9_.-]+", "_", resumo["arquivo"])
    return Response(resumo["conteudo"], media_type=XLSX,
                    headers={"Content-Disposition": f'attachment; filename="{nome}"'})


@rota.get("/historico")
def historico(request: Request, busca: str = ""):
    u = exigir(request, "deliberacao")
    if busca:
        t = f"%{busca}%"
        lista = db.todos("SELECT * FROM fichas WHERE nome_aluno LIKE ? OR ra LIKE ? "
                         "ORDER BY id DESC LIMIT 300", (t, t))
    else:
        lista = db.todos("SELECT * FROM fichas ORDER BY id DESC LIMIT 300")
    return pagina(request, "deliberacao/historico.html", usuario=u, lista=lista, busca=busca)
