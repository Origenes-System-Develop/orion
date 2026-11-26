"""Ponto por QR code.

Como funciona
-------------
* Cada funcionário tem um LINK PESSOAL ("Meu ponto"). Aberto no celular dele,
  mostra um QR code que muda a cada 30 segundos (assinado com um segredo só dele).
  Por isso uma foto do QR não serve depois de 1 minuto e meio.
* Um tablet/celular na entrada fica na página "Terminal de ponto" e lê o QR pela
  câmera (ou por um leitor USB, que funciona como teclado).
* A 1ª leitura do dia é ENTRADA, a 2ª SAÍDA, a 3ª ENTRADA... Leituras repetidas
  em poucos minutos são ignoradas.
* Quem não tem celular pode usar um CARTÃO impresso com QR fixo (menos seguro,
  por isso fica desligado até ser ligado para aquele funcionário).
* Correções manuais exigem justificativa e nunca apagam o registro original:
  ele fica "anulado" e aparece no histórico.
"""

import calendar
import hashlib
import hmac
import io
import secrets
import time
from datetime import date, datetime, timedelta

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

from nucleo import db
from nucleo.qr import qr_svg
from nucleo.web import agora, agora_txt, avisar, exigir, hoje, pagina, registrar, usuario_atual, pode

rota = APIRouter()

PASSO = 30          # segundos de cada QR
JANELAS_ACEITAS = 3  # QR atual e os 2 anteriores (até ~90 s)
DIAS_SEMANA = ["seg", "ter", "qua", "qui", "sex", "sáb", "dom"]
MESES = ["janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto",
         "setembro", "outubro", "novembro", "dezembro"]


def ir(url):
    return RedirectResponse(url, status_code=303)


# ------------------------------------------------------------------ códigos

def _assinatura(segredo, fid, janela):
    return hmac.new(segredo.encode(), f"{fid}.{janela}".encode(), hashlib.sha256).hexdigest()[:10]


def codigo_rotativo(func, janela=None):
    janela = janela if janela is not None else int(time.time() // PASSO)
    return f"ORP1.{func['id']}.{janela}.{_assinatura(func['segredo'], func['id'], janela)}"


def codigo_cartao(func):
    return f"ORC1.{func['cartao_codigo']}"


def identificar(codigo: str):
    """Devolve (funcionario, origem) ou (None, mensagem_de_erro)."""
    c = (codigo or "").strip()
    if c.startswith("ORP1."):
        try:
            _, fid, janela, assin = c.split(".")
            fid, janela = int(fid), int(janela)
        except ValueError:
            return None, "QR code não reconhecido."
        f = db.um("SELECT * FROM funcionarios WHERE id = ? AND ativo = 1", (fid,))
        if not f:
            return None, "Funcionário não encontrado ou desativado."
        if not hmac.compare_digest(assin, _assinatura(f["segredo"], fid, janela)):
            return None, "QR code inválido."
        atual = int(time.time() // PASSO)
        if not (atual - JANELAS_ACEITAS < janela <= atual + 1):
            return None, "Este QR code já expirou. Mostre o QR que está na tela agora."
        return f, "qr"
    if c.startswith("ORC1."):
        f = db.um("SELECT * FROM funcionarios WHERE cartao_codigo = ? AND ativo = 1", (c[5:],))
        if not f:
            return None, "Cartão não reconhecido."
        if not f["cartao_fixo"]:
            return None, "Este cartão foi desativado. Procure a secretaria."
        return f, "cartao"
    return None, "Este QR code não é do ponto do Órion."


# ------------------------------------------------------------------ marcações

def marcacoes_do_dia(fid, dia):
    return db.todos("SELECT * FROM marcacoes WHERE funcionario_id = ? AND anulada = 0 "
                    "AND substr(quando, 1, 10) = ? ORDER BY quando", (fid, str(dia)))


def tipo_da_posicao(i):
    return "entrada" if i % 2 == 0 else "saida"


def bater_ponto(func, origem):
    """Registra a marcação. Devolve dict com tipo, hora e se foi repetida."""
    intervalo = int(db.get_config("ponto_intervalo_min", "2") or 2)
    agora_ = agora()
    do_dia = marcacoes_do_dia(func["id"], agora_.date())
    if do_dia:
        ultima = datetime.strptime(do_dia[-1]["quando"], "%Y-%m-%d %H:%M:%S")
        if agora_ - ultima < timedelta(minutes=intervalo):
            return {"repetida": True, "tipo": tipo_da_posicao(len(do_dia) - 1),
                    "hora": ultima.strftime("%H:%M")}
    tipo = tipo_da_posicao(len(do_dia))
    db.executar("INSERT INTO marcacoes(funcionario_id, quando, origem, criada_em) VALUES (?,?,?,?)",
                (func["id"], agora_.strftime("%Y-%m-%d %H:%M:%S"), origem, agora_txt()))
    return {"repetida": False, "tipo": tipo, "hora": agora_.strftime("%H:%M")}


def minutos_trabalhados(marcas):
    total = 0
    for i in range(0, len(marcas) - 1, 2):
        e = datetime.strptime(marcas[i]["quando"], "%Y-%m-%d %H:%M:%S")
        s = datetime.strptime(marcas[i + 1]["quando"], "%Y-%m-%d %H:%M:%S")
        total += int((s - e).total_seconds() // 60)
    return total


def hm(minutos):
    if minutos is None:
        return ""
    sinal = "-" if minutos < 0 else ""
    m = abs(int(minutos))
    return f"{sinal}{m // 60:02d}:{m % 60:02d}"


# ------------------------------------------------------------------ início e terminal

@rota.get("/ponto")
def inicio(request: Request):
    u = exigir(request, "ponto")
    funcs = db.todos("SELECT * FROM funcionarios WHERE ativo = 1 ORDER BY nome")
    situacao = []
    for f in funcs:
        m = marcacoes_do_dia(f["id"], hoje())
        situacao.append({"f": f, "marcas": [x["quando"][11:16] for x in m],
                         "dentro": len(m) % 2 == 1})
    return pagina(request, "ponto/inicio.html", usuario=u, situacao=situacao)


@rota.get("/ponto/terminal")
def terminal(request: Request):
    u = exigir(request, "ponto")
    return pagina(request, "ponto/terminal.html", usuario=u)


@rota.post("/ponto/terminal/ler")
async def terminal_ler(request: Request):
    u = usuario_atual(request)
    if not u or not pode(u, "ponto"):
        return JSONResponse({"ok": False, "mensagem": "O terminal saiu do sistema. "
                             "Entre de novo com um usuário do Ponto."}, status_code=401)
    corpo = await request.json()
    func, origem = identificar(corpo.get("codigo", ""))
    if not func:
        return {"ok": False, "mensagem": origem}
    r = bater_ponto(func, origem)
    return {"ok": True, "nome": func["nome"], "tipo": r["tipo"], "hora": r["hora"],
            "repetida": r["repetida"]}


# ------------------------------------------------------------------ "Meu ponto" (celular do funcionário)

def func_por_link(token):
    return db.um("SELECT * FROM funcionarios WHERE link_token = ? AND ativo = 1", (token,))


@rota.get("/meu-ponto/{token}")
def meu_ponto(request: Request, token: str):
    f = func_por_link(token)
    if not f:
        return HTMLResponse("<h1 style='font-family:sans-serif'>Link inválido ou desativado. "
                            "Procure a secretaria.</h1>", status_code=404)
    marcas = marcacoes_do_dia(f["id"], hoje())
    return pagina(request, "ponto/meu_ponto.html", usuario=None, f=f, token=token,
                  marcas=[{"hora": m["quando"][11:16], "tipo": tipo_da_posicao(i)}
                          for i, m in enumerate(marcas)])


@rota.get("/meu-ponto/{token}/qr")
def meu_ponto_qr(token: str):
    f = func_por_link(token)
    if not f:
        return JSONResponse({"erro": "link inválido"}, status_code=404)
    agora_s = time.time()
    resta = PASSO - int(agora_s % PASSO)
    return {"svg": str(qr_svg(codigo_rotativo(dict(f)), tamanho=300)), "resta": resta,
            "marcas": [{"hora": m["quando"][11:16], "tipo": tipo_da_posicao(i)}
                       for i, m in enumerate(marcacoes_do_dia(f["id"], hoje()))]}


# ------------------------------------------------------------------ funcionários

@rota.get("/ponto/funcionarios")
def funcionarios(request: Request):
    u = exigir(request, "ponto")
    lista = db.todos("SELECT * FROM funcionarios ORDER BY ativo DESC, nome")
    return pagina(request, "ponto/funcionarios.html", usuario=u, lista=lista)


@rota.get("/ponto/funcionarios/novo")
def func_novo(request: Request):
    u = exigir(request, "ponto")
    return pagina(request, "ponto/func_form.html", usuario=u, item=None)


@rota.get("/ponto/funcionarios/{fid}/editar")
def func_editar(request: Request, fid: int):
    u = exigir(request, "ponto")
    item = db.um("SELECT * FROM funcionarios WHERE id = ?", (fid,))
    return pagina(request, "ponto/func_form.html", usuario=u, item=item,
                  jornada=hm(item["jornada_min"]) if item and item["jornada_min"] else "")


def ler_hora(txt):
    """'8', '8:30', '08h30', '0830' -> minutos desde 00:00 (ou None)."""
    t = (txt or "").strip().lower().replace("h", ":").replace(".", ":")
    if not t:
        return None
    if t.isdigit() and len(t) in (3, 4):
        t = t[:-2] + ":" + t[-2:]
    partes = t.split(":")
    try:
        h = int(partes[0])
        m = int(partes[1]) if len(partes) > 1 and partes[1] else 0
    except ValueError:
        return None
    if not (0 <= h <= 23 and 0 <= m <= 59):
        return None
    return h * 60 + m


@rota.post("/ponto/funcionarios/salvar")
async def func_salvar(request: Request):
    u = exigir(request, "ponto")
    f = await request.form()
    fid = int(f.get("id") or 0)
    nome = (f.get("nome") or "").strip()
    if not nome:
        avisar(request, "Preencha o nome do funcionário.", "erro")
        return ir(f"/ponto/funcionarios/{fid}/editar" if fid else "/ponto/funcionarios/novo")
    jornada = ler_hora(f.get("jornada")) if f.get("jornada") else None
    dados = [nome, (f.get("cargo") or "").strip(), (f.get("matricula") or "").strip(), jornada]
    if fid:
        db.executar("UPDATE funcionarios SET nome=?, cargo=?, matricula=?, jornada_min=? WHERE id=?",
                    dados + [fid])
    else:
        fid = db.executar("INSERT INTO funcionarios(nome, cargo, matricula, jornada_min, segredo, "
                          "link_token, cartao_codigo) VALUES (?,?,?,?,?,?,?)",
                          dados + [secrets.token_hex(16), secrets.token_urlsafe(16),
                                   secrets.token_urlsafe(9)])
    registrar(u, "ponto", "salvou funcionário", nome)
    avisar(request, f"Pronto! {nome} foi salvo(a).")
    return ir(f"/ponto/funcionarios/{fid}")


@rota.get("/ponto/funcionarios/{fid}")
def func_ver(request: Request, fid: int):
    u = exigir(request, "ponto")
    f = db.um("SELECT * FROM funcionarios WHERE id = ?", (fid,))
    if not f:
        return ir("/ponto/funcionarios")
    link = str(request.base_url).rstrip("/") + f"/meu-ponto/{f['link_token']}"
    return pagina(request, "ponto/funcionario.html", usuario=u, f=f, link=link,
                  qr_link=qr_svg(link, 240),
                  qr_cartao=qr_svg(codigo_cartao(f), 200) if f["cartao_fixo"] else None)


@rota.post("/ponto/funcionarios/{fid}/acao")
def func_acao(request: Request, fid: int, acao: str = Form(...)):
    u = exigir(request, "ponto")
    f = db.um("SELECT * FROM funcionarios WHERE id = ?", (fid,))
    if not f:
        return ir("/ponto/funcionarios")
    msgs = {
        "novo_link": ("UPDATE funcionarios SET link_token = ?, segredo = ? WHERE id = ?",
                      (secrets.token_urlsafe(16), secrets.token_hex(16), fid),
                      "Pronto! Novo link criado. O link antigo parou de funcionar."),
        "cartao_on": ("UPDATE funcionarios SET cartao_fixo = 1 WHERE id = ?", (fid,),
                      "Pronto! Cartão impresso ligado. Imprima o cartão abaixo."),
        "cartao_off": ("UPDATE funcionarios SET cartao_fixo = 0 WHERE id = ?", (fid,),
                       "Pronto! O cartão impresso foi desligado."),
        "novo_cartao": ("UPDATE funcionarios SET cartao_codigo = ? WHERE id = ?",
                        (secrets.token_urlsafe(9), fid),
                        "Pronto! Novo cartão gerado. O cartão antigo parou de funcionar."),
        "desativar": ("UPDATE funcionarios SET ativo = 0 WHERE id = ?", (fid,),
                      f"Pronto! {f['nome']} foi desativado(a). O histórico continua guardado."),
        "ativar": ("UPDATE funcionarios SET ativo = 1 WHERE id = ?", (fid,),
                   f"Pronto! {f['nome']} foi reativado(a)."),
    }
    if acao in msgs:
        sql, p, msg = msgs[acao]
        db.executar(sql, p)
        registrar(u, "ponto", f"funcionário: {acao}", f["nome"])
        avisar(request, msg)
    return ir(f"/ponto/funcionarios/{fid}")


# ------------------------------------------------------------------ correções

@rota.get("/ponto/marcacoes")
def marcacoes(request: Request, funcionario: int = 0, data: str = ""):
    u = exigir(request, "ponto")
    funcs = db.todos("SELECT * FROM funcionarios ORDER BY ativo DESC, nome")
    dia = data or hoje().isoformat()
    lista = []
    f = None
    if funcionario:
        f = db.um("SELECT * FROM funcionarios WHERE id = ?", (funcionario,))
        todas = db.todos("SELECT * FROM marcacoes WHERE funcionario_id = ? AND substr(quando,1,10) = ? "
                         "ORDER BY quando, id", (funcionario, dia))
        pos = 0
        for m in todas:
            item = dict(m)
            if not m["anulada"]:
                item["tipo"] = tipo_da_posicao(pos)
                pos += 1
            lista.append(item)
    return pagina(request, "ponto/marcacoes.html", usuario=u, funcs=funcs, f=f, dia=dia,
                  lista=lista)


@rota.post("/ponto/marcacoes/incluir")
def marcacao_incluir(request: Request, funcionario: int = Form(...), data: str = Form(...),
                     hora: str = Form(...), justificativa: str = Form(...)):
    u = exigir(request, "ponto")
    volta = f"/ponto/marcacoes?funcionario={funcionario}&data={data}"
    minutos = ler_hora(hora)
    try:
        dia = date.fromisoformat(data)
    except ValueError:
        dia = None
    if minutos is None or dia is None:
        avisar(request, "Hora ou data inválida. Escreva a hora assim: 07:30.", "erro")
        return ir(volta)
    if len(justificativa.strip()) < 5:
        avisar(request, "Escreva a justificativa da correção (obrigatória).", "erro")
        return ir(volta)
    quando = f"{dia.isoformat()} {minutos // 60:02d}:{minutos % 60:02d}:00"
    f = db.um("SELECT nome FROM funcionarios WHERE id = ?", (funcionario,))
    db.executar("INSERT INTO marcacoes(funcionario_id, quando, origem, justificativa, usuario_id, "
                "usuario_nome, criada_em) VALUES (?,?,?,?,?,?,?)",
                (funcionario, quando, "manual", justificativa.strip(), u["id"], u["nome"], agora_txt()))
    registrar(u, "ponto", "incluiu marcação manual", f"{f['nome']} {quando[:16]}: {justificativa}")
    avisar(request, f"Pronto! Marcação das {quando[11:16]} incluída para {f['nome']}.")
    return ir(volta)


@rota.post("/ponto/marcacoes/{mid}/anular")
def marcacao_anular(request: Request, mid: int, justificativa: str = Form(...),
                    nova_hora: str = Form("")):
    """Anula a marcação. Se vier nova_hora, inclui a marcação corrigida no lugar."""
    u = exigir(request, "ponto")
    m = db.um("SELECT m.*, f.nome FROM marcacoes m JOIN funcionarios f ON f.id = m.funcionario_id "
              "WHERE m.id = ?", (mid,))
    if not m:
        return ir("/ponto/marcacoes")
    volta = f"/ponto/marcacoes?funcionario={m['funcionario_id']}&data={m['quando'][:10]}"
    if len(justificativa.strip()) < 5:
        avisar(request, "Escreva a justificativa da correção (obrigatória).", "erro")
        return ir(volta)
    minutos = ler_hora(nova_hora) if nova_hora.strip() else None
    if nova_hora.strip() and minutos is None:
        avisar(request, "Nova hora inválida. Escreva assim: 07:30.", "erro")
        return ir(volta)
    with db.conectar() as c:
        c.execute("UPDATE marcacoes SET anulada = 1, justificativa = COALESCE(justificativa || ' | ', '') "
                  "|| ? WHERE id = ?", (f"Anulada por {u['nome']}: {justificativa.strip()}", mid))
        if minutos is not None:
            quando = f"{m['quando'][:10]} {minutos // 60:02d}:{minutos % 60:02d}:00"
            c.execute("INSERT INTO marcacoes(funcionario_id, quando, origem, justificativa, usuario_id, "
                      "usuario_nome, criada_em) VALUES (?,?,?,?,?,?,?)",
                      (m["funcionario_id"], quando, "manual",
                       f"Corrigida de {m['quando'][11:16]}: {justificativa.strip()}",
                       u["id"], u["nome"], agora_txt()))
    if minutos is not None:
        registrar(u, "ponto", "alterou marcação",
                  f"{m['nome']} {m['quando'][:16]} → {minutos // 60:02d}:{minutos % 60:02d}: {justificativa}")
        avisar(request, f"Pronto! Marcação de {m['nome']} alterada.")
    else:
        registrar(u, "ponto", "anulou marcação", f"{m['nome']} {m['quando'][:16]}: {justificativa}")
        avisar(request, f"Pronto! Marcação das {m['quando'][11:16]} anulada.")
    return ir(volta)


# ------------------------------------------------------------------ relatório mensal

def dados_relatorio(ano, mes, fid=0):
    funcs = db.todos("SELECT * FROM funcionarios WHERE (? = 0 AND ativo = 1) OR id = ? ORDER BY nome",
                     (fid, fid))
    ndias = calendar.monthrange(ano, mes)[1]
    prefixo = f"{ano:04d}-{mes:02d}"
    saida = []
    for f in funcs:
        todas = db.todos("SELECT * FROM marcacoes WHERE funcionario_id = ? AND anulada = 0 "
                         "AND substr(quando, 1, 7) = ? ORDER BY quando", (f["id"], prefixo))
        por_dia = {}
        for m in todas:
            por_dia.setdefault(int(m["quando"][8:10]), []).append(m)
        dias, total = [], 0
        for d in range(1, ndias + 1):
            dt = date(ano, mes, d)
            marcas = por_dia.get(d, [])
            mins = minutos_trabalhados(marcas)
            total += mins
            dias.append({
                "dia": d, "semana": DIAS_SEMANA[dt.weekday()], "fim_semana": dt.weekday() >= 5,
                "horas": [m["quando"][11:16] + ("*" if m["origem"] == "manual" else "") for m in marcas],
                "total": hm(mins) if marcas else "",
                "incompleto": len(marcas) % 2 == 1,
                "obs": "; ".join(m["justificativa"] for m in marcas if m["justificativa"]),
            })
        saida.append({"f": f, "dias": dias, "total": hm(total),
                      "dias_trabalhados": sum(1 for x in dias if x["horas"])})
    colunas = max([len(x["horas"]) for r in saida for x in r["dias"]] + [4])
    if colunas % 2:
        colunas += 1
    return saida, colunas


def ler_mes(mes: str):
    try:
        ano, m = (int(x) for x in mes.split("-"))
        date(ano, m, 1)
        return ano, m
    except (ValueError, AttributeError):
        h = hoje()
        return h.year, h.month


@rota.get("/ponto/relatorio")
def relatorio(request: Request, mes: str = "", funcionario: int = 0):
    u = exigir(request, "ponto")
    ano, m = ler_mes(mes)
    dados, colunas = dados_relatorio(ano, m, funcionario)
    funcs = db.todos("SELECT * FROM funcionarios ORDER BY ativo DESC, nome")
    return pagina(request, "ponto/relatorio.html", usuario=u, dados=dados, colunas=colunas,
                  mes=f"{ano:04d}-{m:02d}", nome_mes=f"{MESES[m - 1]} de {ano}", funcs=funcs,
                  funcionario=funcionario)


@rota.get("/ponto/relatorio.xlsx")
def relatorio_xlsx(request: Request, mes: str = "", funcionario: int = 0):
    exigir(request, "ponto")
    ano, m = ler_mes(mes)
    dados, colunas = dados_relatorio(ano, m, funcionario)
    escola = db.get_config("escola_nome", "Escola")
    wb = Workbook()
    wb.remove(wb.active)
    fino = Side(style="thin", color="999999")
    borda = Border(left=fino, right=fino, top=fino, bottom=fino)
    cab_fill = PatternFill("solid", fgColor="1E4E8C")
    for r in dados or [{"f": {"nome": "Sem funcionários"}, "dias": [], "total": "", "dias_trabalhados": 0}]:
        f = r["f"]
        ws = wb.create_sheet(title=(f["nome"][:28] or "Funcionário").replace("/", "-"))
        ws.append([escola])
        ws.append([f"Folha de ponto — {MESES[m - 1]} de {ano}"])
        ws.append([f"Funcionário: {f['nome']}", "", "", f"Cargo: {f['cargo'] or ''}" if 'cargo' in f.keys() else ""])
        ws.append([])
        cab = ["Dia", "Semana"] + [("Entrada" if i % 2 == 0 else "Saída") for i in range(colunas)] + ["Total", "Observações"]
        ws.append(cab)
        for c in ws[5]:
            c.font = Font(bold=True, color="FFFFFF")
            c.fill = cab_fill
            c.alignment = Alignment(horizontal="center")
            c.border = borda
        for d in r["dias"]:
            horas = d["horas"] + [""] * (colunas - len(d["horas"]))
            ws.append([d["dia"], d["semana"]] + horas + [d["total"], d["obs"]])
            for c in ws[ws.max_row]:
                c.border = borda
                c.alignment = Alignment(horizontal="center")
                if d["fim_semana"]:
                    c.fill = PatternFill("solid", fgColor="EEEEEE")
        ws.append([])
        ws.append([f"Dias com registro: {r['dias_trabalhados']}", "", "", f"Total de horas: {r['total']}"])
        ws.append(["* = marcação incluída ou corrigida manualmente"])
        ws.append([])
        ws.append(["_______________________________", "", "", "", "_______________________________"])
        ws.append(["Assinatura do funcionário", "", "", "", "Assinatura do responsável"])
        ws["A1"].font = Font(bold=True, size=14)
        ws["A2"].font = Font(bold=True, size=12)
        ws.column_dimensions["A"].width = 6
        ws.column_dimensions["B"].width = 9
        for i in range(colunas + 1):
            ws.column_dimensions[chr(ord("C") + i)].width = 10
        ws.column_dimensions[chr(ord("C") + colunas + 1)].width = 50
    buf = io.BytesIO()
    wb.save(buf)
    nome = f"ponto_{ano:04d}-{m:02d}.xlsx"
    return Response(buf.getvalue(),
                    media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="{nome}"'})
