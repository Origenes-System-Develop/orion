"""Refeitório: estoque de alimentos, entradas/saídas e relatório para o pedido.

SUPOSIÇÕES (a confirmar com o Gregório e o João):
* Cada alimento tem uma unidade base (kg, L ou un). Tudo é guardado nela.
* Opcionalmente tem uma embalagem (ex.: "saco" = 5 kg), para digitar "1 saco e 1/3".
* Pedido sugerido = estoque ideal - estoque atual (se não houver ideal: 2x o mínimo),
  arredondado para cima em embalagens inteiras.
"""

import io
import math
import re
from datetime import date, timedelta
from fractions import Fraction

from fastapi import APIRouter, Form, Request
from fastapi.responses import RedirectResponse, Response
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill

from nucleo import db
from nucleo.web import agora_txt, avisar, data_br, exigir, hoje, ler_data_br, numero_br, pagina, registrar

rota = APIRouter(prefix="/refeitorio")

UNIDADES = {"kg": "quilos (kg)", "L": "litros (L)", "un": "unidades"}
TIPOS = {"entrada": "Entrada (chegou)", "saida": "Saída (usado)",
         "contagem": "Contagem (conferi na prateleira)"}

EPS = 1e-9


def ir(url):
    return RedirectResponse(url, status_code=303)


# ------------------------------------------------------------------ leitura de quantidades

PALAVRAS = {"meio": Fraction(1, 2), "meia": Fraction(1, 2), "um": Fraction(1), "uma": Fraction(1),
            "dois": Fraction(2), "duas": Fraction(2), "tres": Fraction(3), "três": Fraction(3),
            "quatro": Fraction(4), "cinco": Fraction(5), "um terco": Fraction(1, 3),
            "um terço": Fraction(1, 3), "um quarto": Fraction(1, 4), "dois tercos": Fraction(2, 3),
            "dois terços": Fraction(2, 3), "tres quartos": Fraction(3, 4),
            "três quartos": Fraction(3, 4)}

RE_NUM = re.compile(
    r"^\s*(?:(?P<int>\d+)\s+(?P<a>\d+)\s*/\s*(?P<b>\d+)"      # 1 1/2
    r"|(?P<a2>\d+)\s*/\s*(?P<b2>\d+)"                         # 1/3
    r"|(?P<dec>\d+(?:[.,]\d+)?)"                              # 2,5
    r"|(?P<pal>(?:um|dois|tr[eê]s)\s+(?:ter[cç]os?|quartos?)|meio|meia|uma?|duas?|dois|tr[eê]s|quatro|cinco))"
    r"\s*(?P<resto>.*)$", re.I)

FATOR_BASE = {  # texto da unidade -> (grupo, fator para a unidade base do grupo)
    "kg": ("kg", 1), "kgs": ("kg", 1), "quilo": ("kg", 1), "quilos": ("kg", 1), "k": ("kg", 1),
    "g": ("kg", Fraction(1, 1000)), "gr": ("kg", Fraction(1, 1000)), "grama": ("kg", Fraction(1, 1000)),
    "gramas": ("kg", Fraction(1, 1000)),
    "l": ("L", 1), "lt": ("L", 1), "litro": ("L", 1), "litros": ("L", 1),
    "ml": ("L", Fraction(1, 1000)),
    "un": ("un", 1), "und": ("un", 1), "unidade": ("un", 1), "unidades": ("un", 1),
}


def _sem_plural(p):
    p = p.lower().strip()
    return re.sub(r"(s|es)$", "", p) if len(p) > 3 else p


def _numero(txt):
    """Lê o número do começo do texto. Devolve (Fraction, resto) ou (None, txt)."""
    m = RE_NUM.match(txt)
    if not m:
        return None, txt
    if m.group("int"):
        v = Fraction(int(m.group("int"))) + Fraction(int(m.group("a")), int(m.group("b")))
    elif m.group("a2"):
        if int(m.group("b2")) == 0:
            return None, txt
        v = Fraction(int(m.group("a2")), int(m.group("b2")))
    elif m.group("dec"):
        v = Fraction(m.group("dec").replace(",", "."))
    else:
        pal = re.sub(r"\s+", " ", m.group("pal").lower())
        v = PALAVRAS.get(pal) or PALAVRAS.get(pal.replace("ç", "c").replace("ê", "e"))
        if v is None:
            return None, txt
    resto = m.group("resto").strip()
    resto = re.sub(r"^(de|do|da)\s+", "", resto, flags=re.I)
    return v, resto


def ler_quantidade(texto, alimento):
    """'1 saco e 1/3', '2,5 kg', '500 g', 'meio saco' -> (quantidade na unidade base, erro).

    Devolve (None, mensagem) se não entendeu.
    """
    t = (texto or "").strip().lower()
    if not t:
        return None, "Escreva a quantidade."
    base = alimento["unidade"]
    emb_nome = (alimento["embalagem_nome"] or "").strip().lower()
    emb_qtd = alimento["embalagem_qtd"] or 0
    partes = [p for p in re.split(r"\s+e\s+|\s*\+\s*", t) if p.strip()]
    total = Fraction(0)
    ultima_unidade = None  # "base" ou "emb"
    for p in partes:
        v, resto = _numero(p)
        if v is None:
            return None, f"Não entendi “{p.strip()}”. Exemplos: 2,5 kg · 500 g · 1 saco e 1/3."
        un = resto.lower().strip(" .")
        if not un:
            if ultima_unidade == "emb":
                total += v * Fraction(str(emb_qtd))
            elif ultima_unidade == "base" or ultima_unidade is None:
                total += v
                ultima_unidade = ultima_unidade or "base"
            continue
        if emb_nome and emb_qtd and (un == emb_nome or _sem_plural(un) == _sem_plural(emb_nome)):
            total += v * Fraction(str(emb_qtd))
            ultima_unidade = "emb"
            continue
        if un in FATOR_BASE:
            grupo, fator = FATOR_BASE[un]
            if grupo != base:
                return None, (f"Este alimento é controlado em {UNIDADES[base]}, mas você escreveu "
                              f"“{un}”.")
            total += v * Fraction(fator)
            ultima_unidade = "base"
            continue
        dica = f" ou “{emb_nome}”" if emb_nome and emb_qtd else ""
        return None, (f"Não conheço a medida “{un}”. Use {base}{dica}.")
    q = float(total)
    if q <= 0:
        return None, "A quantidade precisa ser maior que zero."
    return round(q, 4), None


def formatar_embalagens(qtd, alimento):
    """6.6667 (saco de 5 kg) -> '1 saco e 1/3'."""
    nome = (alimento["embalagem_nome"] or "").strip()
    emb = alimento["embalagem_qtd"] or 0
    if not nome or not emb or qtd is None:
        return ""
    n = qtd / emb
    inteiro = int(math.floor(n + 0.001))
    resto = n - inteiro
    fr = {0.25: "1/4", 0.5: "1/2", 0.75: "3/4", 1 / 3: "1/3", 2 / 3: "2/3"}
    achou = next((txt for v, txt in fr.items() if abs(resto - v) < 0.02), None)
    plural = nome if inteiro == 1 else (nome + "s" if not nome.endswith("s") else nome)
    if resto < 0.02:
        return f"{inteiro} {plural}" if inteiro or not qtd else "0"
    if achou:
        return f"{inteiro} {plural} e {achou}" if inteiro else f"{achou} de {nome}"
    return f"{numero_br(n, 2)} {nome}s"


def mostrar_qtd(qtd, alimento):
    """'6,67 kg (1 saco e 1/3)'"""
    base = f"{numero_br(qtd, 3)} {alimento['unidade']}"
    emb = formatar_embalagens(qtd, alimento) if qtd and qtd > 0 else ""
    return f"{base} ({emb})" if emb else base


# ------------------------------------------------------------------ cálculos de estoque

def estoque_atual(alimento_id):
    r = db.um("SELECT COALESCE(SUM(quantidade), 0) q FROM mov_estoque WHERE alimento_id = ?",
              (alimento_id,))
    return round(r["q"], 4)


def lista_estoque(busca=""):
    sql = ("SELECT a.*, COALESCE((SELECT SUM(quantidade) FROM mov_estoque m WHERE m.alimento_id = a.id), 0) "
           "AS atual FROM alimentos a WHERE a.ativo = 1 ")
    p = []
    if busca:
        sql += "AND (a.nome LIKE ? OR a.categoria LIKE ?) "
        p = [f"%{busca}%"] * 2
    saida = []
    for r in db.todos(sql + "ORDER BY a.categoria, a.nome", p):
        d = dict(r)
        d["atual"] = round(d["atual"], 4)
        d["baixo"] = d["atual"] <= d["estoque_min"] + EPS and d["estoque_min"] > 0 or d["atual"] <= EPS
        d["texto"] = mostrar_qtd(d["atual"], d)
        saida.append(d)
    return saida


def itens_em_falta():
    """Alimentos com estoque no mínimo ou abaixo (só os que têm mínimo definido)."""
    return [d for d in lista_estoque() if d["estoque_min"] > 0 and d["atual"] <= d["estoque_min"] + EPS]


def validades_proximas(alimento_id, atual, dias):
    """Distribui o estoque atual entre as últimas entradas (as mais novas ficam por último a
    ser usadas) e devolve os lotes que ainda têm produto e vencem em até `dias` dias."""
    lotes = db.todos("SELECT quando, quantidade, validade FROM mov_estoque WHERE alimento_id = ? "
                     "AND tipo != 'saida' AND quantidade > 0 ORDER BY quando DESC, id DESC",
                     (alimento_id,))
    restante, vencendo = atual, []
    limite = (hoje() + timedelta(days=dias)).isoformat()
    for l in lotes:
        if restante <= EPS:
            break
        parte = min(restante, l["quantidade"])
        restante -= parte
        if l["validade"] and l["validade"] <= limite:
            vencendo.append({"validade": l["validade"], "quantidade": parte,
                             "vencido": l["validade"] < hoje().isoformat()})
    return vencendo


def pedido_sugerido():
    itens = []
    for d in itens_em_falta():
        alvo = d["estoque_ideal"] or d["estoque_min"] * 2
        falta = max(alvo - d["atual"], 0)
        emb = d["embalagem_qtd"] or 0
        if emb and falta > 0:
            n = math.ceil(falta / emb - EPS)
            itens.append(d | {"pedir": n * emb, "pedir_emb": n, "pedir_txt": formatar_embalagens(n * emb, d)
                              + f" ({numero_br(n * emb, 3)} {d['unidade']})"})
        else:
            itens.append(d | {"pedir": falta, "pedir_emb": None,
                              "pedir_txt": f"{numero_br(falta, 3)} {d['unidade']}"})
    return itens


# ------------------------------------------------------------------ páginas

@rota.get("")
def inicio(request: Request, busca: str = ""):
    u = exigir(request, "refeitorio")
    itens = lista_estoque(busca)
    dias = int(db.get_config("refeitorio_dias_validade", "15") or 15)
    vencendo = []
    for d in itens:
        for v in validades_proximas(d["id"], d["atual"], dias):
            vencendo.append(v | {"nome": d["nome"], "unidade": d["unidade"], "id": d["id"]})
    vencendo.sort(key=lambda v: v["validade"])
    return pagina(request, "refeitorio/inicio.html", usuario=u, itens=itens, busca=busca,
                  vencendo=vencendo, dias=dias, n_falta=sum(1 for d in itens if d["baixo"]))


@rota.get("/alimentos/novo")
def novo(request: Request):
    u = exigir(request, "refeitorio")
    return pagina(request, "refeitorio/alimento_form.html", usuario=u, item=None, unidades=UNIDADES)


@rota.get("/alimentos/{aid}/editar")
def editar(request: Request, aid: int):
    u = exigir(request, "refeitorio")
    item = db.um("SELECT * FROM alimentos WHERE id = ?", (aid,))
    if not item:
        return ir("/refeitorio")
    return pagina(request, "refeitorio/alimento_form.html", usuario=u, item=item, unidades=UNIDADES)


def _num(txt, padrao=None):
    t = (txt or "").strip().replace(",", ".")
    if not t:
        return padrao
    try:
        v = float(t)
    except ValueError:
        raise ValueError(txt)
    if v < 0:
        raise ValueError(txt)
    return v


@rota.post("/alimentos/salvar")
async def salvar(request: Request):
    u = exigir(request, "refeitorio")
    f = await request.form()
    aid = int(f.get("id") or 0)
    nome = (f.get("nome") or "").strip()
    unidade = f.get("unidade") or "kg"
    volta = f"/refeitorio/alimentos/{aid}/editar" if aid else "/refeitorio/alimentos/novo"
    if not nome or unidade not in UNIDADES:
        avisar(request, "Preencha o nome do alimento e escolha a unidade.", "erro")
        return ir(volta)
    try:
        emb_qtd = _num(f.get("embalagem_qtd"))
        minimo = _num(f.get("estoque_min"), 0)
        ideal = _num(f.get("estoque_ideal"))
    except ValueError as e:
        avisar(request, f"“{e}” não é um número válido. Use apenas números, ex.: 2,5.", "erro")
        return ir(volta)
    emb_nome = (f.get("embalagem_nome") or "").strip().lower() or None
    if (emb_nome and not emb_qtd) or (emb_qtd and not emb_nome):
        avisar(request, "Para usar embalagem, preencha o nome (ex.: saco) e quanto cabe nela "
                        "(ex.: 5).", "erro")
        return ir(volta)
    dados = (nome, (f.get("categoria") or "").strip(), unidade, emb_nome, emb_qtd, minimo, ideal)
    if aid:
        db.executar("UPDATE alimentos SET nome=?, categoria=?, unidade=?, embalagem_nome=?, "
                    "embalagem_qtd=?, estoque_min=?, estoque_ideal=? WHERE id=?", dados + (aid,))
    else:
        aid = db.executar("INSERT INTO alimentos(nome, categoria, unidade, embalagem_nome, "
                          "embalagem_qtd, estoque_min, estoque_ideal) VALUES (?,?,?,?,?,?,?)", dados)
    registrar(u, "refeitorio", "salvou alimento", nome)
    avisar(request, f"Pronto! {nome} foi salvo.")
    return ir(f"/refeitorio/alimentos/{aid}")


@rota.post("/alimentos/{aid}/remover")
def remover(request: Request, aid: int):
    u = exigir(request, "refeitorio")
    a = db.um("SELECT * FROM alimentos WHERE id = ?", (aid,))
    if a:
        db.executar("UPDATE alimentos SET ativo = 0 WHERE id = ?", (aid,))
        registrar(u, "refeitorio", "removeu alimento", a["nome"])
        avisar(request, f"Pronto! {a['nome']} saiu da lista. O histórico foi guardado.")
    return ir("/refeitorio")


@rota.get("/alimentos/{aid}")
def ver(request: Request, aid: int):
    u = exigir(request, "refeitorio")
    a = db.um("SELECT * FROM alimentos WHERE id = ?", (aid,))
    if not a:
        return ir("/refeitorio")
    a = dict(a)
    atual = estoque_atual(aid)
    movs = db.todos("SELECT * FROM mov_estoque WHERE alimento_id = ? ORDER BY id DESC LIMIT 100",
                    (aid,))
    return pagina(request, "refeitorio/alimento.html", usuario=u, a=a, atual=atual,
                  atual_txt=mostrar_qtd(atual, a), movs=movs, tipos=TIPOS)


@rota.get("/movimento")
def movimento_pagina(request: Request, alimento: int = 0, tipo: str = "entrada"):
    u = exigir(request, "refeitorio")
    alimentos = db.todos("SELECT * FROM alimentos WHERE ativo = 1 ORDER BY nome")
    return pagina(request, "refeitorio/movimento.html", usuario=u, alimentos=alimentos,
                  alimento=alimento, tipo=tipo if tipo in TIPOS else "entrada", tipos=TIPOS,
                  dados=None)


@rota.post("/movimento")
def movimento_salvar(request: Request, alimento: int = Form(...), tipo: str = Form(...),
                     quantidade: str = Form(...), validade: str = Form(""), obs: str = Form(""),
                     confirmado: str = Form("")):
    u = exigir(request, "refeitorio")
    a = db.um("SELECT * FROM alimentos WHERE id = ? AND ativo = 1", (alimento,))
    volta = f"/refeitorio/movimento?alimento={alimento}&tipo={tipo}"
    if not a or tipo not in TIPOS:
        avisar(request, "Escolha o alimento e o tipo de movimento.", "erro")
        return ir("/refeitorio/movimento")
    if tipo == "contagem" and quantidade.strip() in ("0", "zero"):
        qtd_txt, erro = 0.0, None
    else:
        qtd_txt, erro = ler_quantidade(quantidade, a)
    if erro:
        avisar(request, erro, "erro")
        return ir(volta)
    validade_iso = None
    if validade.strip():
        validade_iso = ler_data_br(validade)
        if not validade_iso:
            avisar(request, "Validade inválida. Use o formato 31/12/2026.", "erro")
            return ir(volta)
    atual = estoque_atual(a["id"])
    if tipo == "entrada":
        delta = qtd_txt
    elif tipo == "saida":
        delta = -qtd_txt
        if qtd_txt > atual + EPS:
            avisar(request, f"Só há {mostrar_qtd(atual, a)} de {a['nome']} no estoque. "
                            "Confira a quantidade da saída.", "erro")
            return ir(volta)
    else:  # contagem: o que a pessoa contou vira o estoque
        delta = round(qtd_txt - atual, 4)
    resumo = {"alimento": a, "tipo": tipo, "tipo_nome": TIPOS[tipo], "texto": quantidade.strip(),
              "qtd": qtd_txt, "qtd_txt": mostrar_qtd(qtd_txt, a), "delta": delta,
              "depois": round(atual + delta, 4), "depois_txt": mostrar_qtd(round(atual + delta, 4), a),
              "atual_txt": mostrar_qtd(atual, a), "validade": validade_iso, "obs": obs.strip()}
    if not confirmado:  # 1º passo: mostra o que entendeu e pede confirmação
        return pagina(request, "refeitorio/confirmar.html", usuario=u, r=resumo)
    db.executar("INSERT INTO mov_estoque(alimento_id, quando, tipo, quantidade, texto, validade, obs, "
                "usuario_id, usuario_nome) VALUES (?,?,?,?,?,?,?,?,?)",
                (a["id"], agora_txt(), tipo, delta, quantidade.strip(), validade_iso, obs.strip() or None,
                 u["id"], u["nome"]))
    registrar(u, "refeitorio", f"estoque: {tipo}",
              f"{a['nome']} {delta:+g} {a['unidade']} (digitado: {quantidade.strip()})")
    avisar(request, f"Pronto! {TIPOS[tipo].split(' (')[0]} de {a['nome']} registrada. "
                    f"Agora há {mostrar_qtd(resumo['depois'], a)}.")
    return ir(f"/refeitorio/alimentos/{a['id']}")


@rota.post("/movimento/{mid}/desfazer")
def desfazer(request: Request, mid: int):
    """Cancela um lançamento errado criando o lançamento contrário (o histórico fica)."""
    u = exigir(request, "refeitorio")
    m = db.um("SELECT m.*, a.nome, a.unidade FROM mov_estoque m JOIN alimentos a ON a.id = m.alimento_id "
              "WHERE m.id = ?", (mid,))
    if not m or m["tipo"] == "estorno" or (m["obs"] or "").startswith("Estorno do lançamento"):
        return ir("/refeitorio")
    if db.um("SELECT 1 FROM mov_estoque WHERE obs = ?", (f"Estorno do lançamento {mid}",)):
        avisar(request, "Este lançamento já foi desfeito.", "info")
        return ir(f"/refeitorio/alimentos/{m['alimento_id']}")
    db.executar("INSERT INTO mov_estoque(alimento_id, quando, tipo, quantidade, texto, obs, usuario_id, "
                "usuario_nome) VALUES (?,?,?,?,?,?,?,?)",
                (m["alimento_id"], agora_txt(), "contagem", -m["quantidade"], "estorno",
                 f"Estorno do lançamento {mid}", u["id"], u["nome"]))
    registrar(u, "refeitorio", "desfez lançamento", f"{m['nome']} lançamento {mid}")
    avisar(request, "Pronto! O lançamento foi desfeito (o histórico continua guardado).")
    return ir(f"/refeitorio/alimentos/{m['alimento_id']}")


@rota.get("/historico")
def historico(request: Request):
    u = exigir(request, "refeitorio")
    lista = db.todos("SELECT m.*, a.nome, a.unidade FROM mov_estoque m JOIN alimentos a "
                     "ON a.id = m.alimento_id ORDER BY m.id DESC LIMIT 300")
    return pagina(request, "refeitorio/historico.html", usuario=u, lista=lista, tipos=TIPOS)


# ------------------------------------------------------------------ pedido

@rota.get("/pedido")
def pedido(request: Request):
    u = exigir(request, "refeitorio")
    return pagina(request, "refeitorio/pedido.html", usuario=u, itens=pedido_sugerido())


@rota.get("/pedido.xlsx")
def pedido_xlsx(request: Request):
    exigir(request, "refeitorio")
    escola = db.get_config("escola_nome", "Escola")
    wb = Workbook()
    ws = wb.active
    ws.title = "Pedido"
    ws.append([escola])
    ws.append([f"Pedido de alimentos — {data_br(hoje())}"])
    ws.append([])
    ws.append(["Alimento", "Categoria", "Estoque atual", "Mínimo", "Quantidade a pedir", "Em embalagens"])
    for c in ws[4]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="1E4E8C")
        c.alignment = Alignment(horizontal="center")
    for d in pedido_sugerido():
        ws.append([d["nome"], d["categoria"] or "", f"{numero_br(d['atual'], 3)} {d['unidade']}",
                   f"{numero_br(d['estoque_min'], 3)} {d['unidade']}",
                   f"{numero_br(d['pedir'], 3)} {d['unidade']}",
                   formatar_embalagens(d["pedir"], d) or ""])
    ws["A1"].font = Font(bold=True, size=14)
    ws["A2"].font = Font(bold=True)
    for col, larg in zip("ABCDEF", (30, 18, 18, 14, 22, 22)):
        ws.column_dimensions[col].width = larg
    buf = io.BytesIO()
    wb.save(buf)
    return Response(buf.getvalue(),
                    media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="pedido_{hoje().isoformat()}.xlsx"'})
