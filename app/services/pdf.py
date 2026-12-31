"""Generación de PDFs: contrato de empeño (A4) y tickets para ticketera térmica (58/80 mm)."""

from datetime import date, datetime
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_JUSTIFY
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen import canvas
from reportlab.platypus import Image, KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from sqlalchemy.orm import Session

from app.schemas.identificador import texto as texto_identificador
from app.services import igv as igv_svc
from app.models import CajaSesion, Empeno, Empresa, MetodoPago, PagoEmpeno, Parametro
from app.services import parametros

RECURSOS = Path(__file__).resolve().parent.parent / "recursos"
LOGO = RECURSOS / "logo.png"
LOGO_BN = RECURSOS / "logo_bn.png"
VERDE = colors.HexColor("#0b7a0b")

TIPOS_PAGO = {"REFRENDO": "Refrendo (renovación)", "ABONO": "Abono a capital", "DESEMPENO": "Desempeño (cancelación)"}


def soles(v: Decimal | None) -> str:
    if v is None:
        return "-"
    return f"S/ {Decimal(v):,.2f}"


def fecha(v: date | datetime | None, hora: bool = False) -> str:
    if v is None:
        return "-"
    return v.strftime("%d/%m/%Y %H:%M" if hora and isinstance(v, datetime) else "%d/%m/%Y")


def tea(tasa_mensual: Decimal) -> Decimal:
    """Tasa efectiva anual equivalente a la tasa mensual."""
    m = float(tasa_mensual) / 100
    return Decimal(str(round(((1 + m) ** 12 - 1) * 100, 2)))


def _param(db: Session, clave: str, defecto: str) -> str:
    return parametros.valor(db, clave, defecto)


def _metodo(db: Session, codigo: str) -> str:
    m = db.get(MetodoPago, codigo)
    return m.nombre if m else codigo


# ======================================================================= contrato A4
def contrato_empeno(db: Session, e: Empeno) -> bytes:
    empresa = db.get(Empresa, 1)
    c = e.cliente
    buffer = BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm,
                            topMargin=14 * mm, bottomMargin=16 * mm,
                            title=f"Contrato {e.codigo}", author=empresa.nombre_comercial)
    estilos = getSampleStyleSheet()
    normal = ParagraphStyle("n", parent=estilos["Normal"], fontSize=8.6, leading=11.2, alignment=TA_JUSTIFY)
    pequeno = ParagraphStyle("p", parent=normal, fontSize=7.8, leading=10)
    titulo = ParagraphStyle("t", parent=normal, fontSize=12, leading=15, alignment=TA_CENTER,
                            fontName="Helvetica-Bold", textColor=VERDE)
    sub = ParagraphStyle("s", parent=normal, fontName="Helvetica-Bold", fontSize=9, spaceBefore=6, spaceAfter=3)

    # Todo texto ingresado por usuarios se escapa: Paragraph interpreta marcado (&, <, >)
    x = lambda v: escape(str(v)) if v else ""  # noqa: E731
    datos_empresa = "<br/>".join(
        v for v in [
            f"<b>{x(empresa.razon_social)}</b>",
            f"RUC {x(empresa.ruc)}" if empresa.ruc else None,
            x(empresa.direccion),
            f"Sucursal: {x(e.sucursal.nombre)}" + (f" - {x(e.sucursal.direccion)}" if e.sucursal.direccion else ""),
            f"Tel. {x(empresa.telefono)}" if empresa.telefono else None,
        ] if v
    )
    cabecera = Table(
        [[Image(str(LOGO), width=42 * mm, height=28 * mm), Paragraph(datos_empresa, normal),
          Paragraph(f"<para align=center><font size=8>CONTRATO N°</font><br/><b><font size=11>{x(e.codigo)}</font></b>"
                    f"<br/><font size=8>{fecha(e.fecha, True)}</font>"
                    f"<br/><font size=7 color='grey'>Atendido por: {x(e.usuario.nombre_completo)}</font></para>",
                    normal)]],
        colWidths=[46 * mm, 74 * mm, 54 * mm],
    )
    cabecera.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("BOX", (2, 0), (2, 0), 1, VERDE),
    ]))

    direccion = ", ".join(x for x in [c.direccion, c.distrito, c.provincia] if x) or "-"
    cliente_tabla = Table(
        [
            ["Cliente:", c.nombre_completo, f"{c.tipo_documento}:", c.numero_documento],
            ["Dirección:", Paragraph(x(direccion), pequeno), "Teléfono:", c.telefono or "-"],
        ],
        colWidths=[20 * mm, 92 * mm, 22 * mm, 40 * mm],
    )
    cliente_tabla.setStyle(TableStyle([
        ("FONTSIZE", (0, 0), (-1, -1), 8.5),
        ("FONTNAME", (0, 0), (0, -1), "Helvetica-Bold"),
        ("FONTNAME", (2, 0), (2, -1), "Helvetica-Bold"),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("BOX", (0, 0), (-1, -1), 0.5, colors.grey),
        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#f4faf4")),
    ]))

    articulos = _tabla_articulos(e, pequeno)

    condiciones = Table(
        [
            ["Monto del préstamo", soles(e.capital_inicial), "Fecha de vencimiento", fecha(e.fecha_vencimiento)],
            ["Tasa de interés mensual", f"{e.tasa_interes_mensual:.2f} %", "Tasa efectiva anual (TEA)",
             f"{tea(e.tasa_interes_mensual):.2f} %"],
            ["Plazo", f"{e.plazo_dias} días", "Periodo de gracia", f"{e.dias_gracia} días"],
            ["Mora diaria (sobre capital)", f"{e.tasa_mora_diaria:.3f} %", "Interés mínimo", f"{e.dias_minimos_cobro} días"],
        ],
        colWidths=[44 * mm, 43 * mm, 44 * mm, 43 * mm],
    )
    condiciones.setStyle(TableStyle([
        ("FONTSIZE", (0, 0), (-1, -1), 8.5),
        ("FONTNAME", (1, 0), (1, -1), "Helvetica-Bold"),
        ("FONTNAME", (3, 0), (3, -1), "Helvetica-Bold"),
        ("GRID", (0, 0), (-1, -1), 0.4, colors.grey),
        ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#f4faf4")),
        ("BACKGROUND", (2, 0), (2, -1), colors.HexColor("#f4faf4")),
    ]))

    interes_periodo = (e.capital_inicial * e.tasa_interes_mensual / 100 * e.plazo_dias / 30).quantize(Decimal("0.01"))
    limite = e.fecha_vencimiento.toordinal() + e.dias_gracia
    clausulas = [
        f"<b>PRIMERA (Objeto).</b> {x(empresa.razon_social)}, en adelante EL ACREEDOR, otorga a EL CLIENTE un préstamo de "
        f"<b>{soles(e.capital_inicial)}</b>, que EL CLIENTE declara recibir a su satisfacción. En garantía del pago, EL "
        "CLIENTE entrega los bienes descritos, declarando bajo juramento ser su legítimo propietario, que se encuentran "
        "libres de cargas y que no provienen de actividad ilícita.",
        f"<b>SEGUNDA (Plazo e intereses).</b> El préstamo vence el <b>{fecha(e.fecha_vencimiento)}</b>. Genera un interés "
        f"compensatorio de {e.tasa_interes_mensual:.2f} % mensual, calculado por días sobre el capital pendiente, con un "
        f"cobro mínimo de {e.dias_minimos_cobro} días. Al vencimiento, el interés estimado es de {soles(interes_periodo)} "
        f"y el total a pagar para recuperar los bienes es de {soles(e.capital_inicial + interes_periodo)}.",
        "<b>TERCERA (Renovación y abonos).</b> EL CLIENTE puede renovar el préstamo (refrendo) pagando los intereses y "
        "la mora generados a la fecha; con ello se inicia un nuevo plazo igual al pactado. También puede abonar a "
        "capital en cualquier momento, reduciendo los intereses futuros.",
        f"<b>CUARTA (Mora y gracia).</b> Vencido el plazo sin pago, se genera una mora de {e.tasa_mora_diaria:.3f} % "
        f"diario sobre el capital pendiente. EL CLIENTE cuenta con un periodo de gracia de {e.dias_gracia} días "
        f"(hasta el {fecha(date.fromordinal(limite))}) para renovar o cancelar.",
        "<b>QUINTA (Ejecución de la garantía).</b> Transcurrido el periodo de gracia sin que EL CLIENTE haya renovado ni "
        "cancelado el préstamo, EL CLIENTE autoriza expresamente a EL ACREEDOR a disponer de los bienes mediante su "
        "venta directa o remate para cobrar la deuda, intereses, mora y gastos.",
        "<b>SEXTA (Custodia y devolución).</b> EL ACREEDOR custodiará los bienes con la diligencia ordinaria. No responde "
        "por el desgaste natural ni por fallas preexistentes. Los bienes se devolverán a EL CLIENTE, o a quien presente "
        "carta poder con firma legalizada, previa cancelación total y presentación de este contrato y del documento de "
        "identidad.",
        "<b>SÉPTIMA (Datos personales).</b> EL CLIENTE autoriza el tratamiento de sus datos personales para la gestión "
        "de este contrato, el envío de recordatorios de pago por teléfono, WhatsApp o correo y el cumplimiento de "
        "obligaciones legales, conforme a la Ley N.° 29733.",
    ]

    pie_firmas = _firmas_con_huella(empresa.nombre_comercial, c, normal)

    historia = [
        cabecera, Spacer(1, 5 * mm),
        Paragraph("CONTRATO DE PRÉSTAMO CON GARANTÍA MOBILIARIA (EMPEÑO)", titulo), Spacer(1, 4 * mm),
        cliente_tabla, Paragraph("Bienes entregados en garantía", sub), articulos,
        Paragraph("Condiciones del préstamo", sub), condiciones, Paragraph("Cláusulas", sub),
    ]
    historia += [Paragraph(t, normal) for t in clausulas]
    if e.observaciones:
        historia += [Paragraph("Observaciones", sub), Paragraph(x(e.observaciones), normal)]
    historia += [
        Spacer(1, 3 * mm),
        KeepTogether([Paragraph("Ambas partes firman en señal de conformidad, en dos ejemplares, en la fecha indicada.",
                                normal), Spacer(1, 2 * mm), pie_firmas]),
    ]
    doc.build(historia)
    return buffer.getvalue()


# ======================================================================= tickets térmicos
class Ticket:
    """Ticket de ancho fijo y alto dinámico para impresora térmica."""

    def __init__(self, db: Session):
        self.ancho = int(_param(db, "ticket_ancho_mm", "80")) * mm
        self.margen = 3 * mm
        self.lineas: list[tuple] = []
        self.empresa = db.get(Empresa, 1)
        self.pie = _param(db, "ticket_pie", "")

    def logo(self):
        self.lineas.append(("logo",))

    def texto(self, t: str, tam: float = 8, negrita: bool = False, centro: bool = False):
        fuente = "Helvetica-Bold" if negrita else "Helvetica"
        util = self.ancho - 2 * self.margen
        palabras, actual = str(t).split(), ""
        for p in palabras:  # ajuste de línea simple
            prueba = f"{actual} {p}".strip()
            if stringWidth(prueba, fuente, tam) > util and actual:
                self.lineas.append(("texto", actual, tam, fuente, centro))
                actual = p
            else:
                actual = prueba
        self.lineas.append(("texto", actual, tam, fuente, centro))

    def fila(self, izq: str, der: str, tam: float = 8, negrita: bool = False):
        self.lineas.append(("fila", izq, der, tam, "Helvetica-Bold" if negrita else "Helvetica"))

    def separador(self):
        self.lineas.append(("sep",))

    def espacio(self, alto: float = 2):
        self.lineas.append(("esp", alto * mm))

    def cabecera(self):
        self.logo()
        e = self.empresa
        self.texto(e.razon_social, 8.5, True, True)
        if e.ruc:
            self.texto(f"RUC {e.ruc}", 8, centro=True)
        if e.direccion:
            self.texto(e.direccion, 7, centro=True)
        if e.telefono:
            self.texto(f"Tel. {e.telefono}", 7, centro=True)
        self.separador()

    def _alto(self, linea) -> float:
        tipo = linea[0]
        if tipo == "logo":
            return 20 * mm
        if tipo == "texto":
            return linea[2] * 1.35
        if tipo == "fila":
            return linea[3] * 1.35
        if tipo == "sep":
            return 3 * mm
        return linea[1]

    def generar(self) -> bytes:
        if self.pie:
            self.separador()
            self.texto(self.pie, 7.5, centro=True)
        alto = sum(self._alto(x) for x in self.lineas) + 2 * self.margen + 6 * mm
        buffer = BytesIO()
        c = canvas.Canvas(buffer, pagesize=(self.ancho, alto))
        y = alto - self.margen
        izq, der = self.margen, self.ancho - self.margen
        for linea in self.lineas:
            h = self._alto(linea)
            tipo = linea[0]
            if tipo == "logo":
                ancho_logo = min(40 * mm, self.ancho - 2 * self.margen)
                c.drawImage(str(LOGO_BN), (self.ancho - ancho_logo) / 2, y - h + 1 * mm, ancho_logo, h - 2 * mm,
                            preserveAspectRatio=True, mask="auto")
            elif tipo == "texto":
                _, t, tam, fuente, centro = linea
                c.setFont(fuente, tam)
                (c.drawCentredString(self.ancho / 2, y - tam, t) if centro else c.drawString(izq, y - tam, t))
            elif tipo == "fila":
                _, a, b, tam, fuente = linea
                c.setFont(fuente, tam)
                c.drawString(izq, y - tam, a)
                c.drawRightString(der, y - tam, b)
            elif tipo == "sep":
                c.setDash(1, 2)
                c.line(izq, y - 1.5 * mm, der, y - 1.5 * mm)
                c.setDash()
            y -= h
        c.showPage()
        c.save()
        return buffer.getvalue()


def ticket_empeno(db: Session, e: Empeno) -> bytes:
    t = Ticket(db)
    t.cabecera()
    t.texto("CONSTANCIA DE EMPEÑO", 9.5, True, True)
    t.texto(e.codigo, 11, True, True)
    t.texto(fecha(e.fecha, True), 7.5, centro=True)
    t.separador()
    t.texto(f"Cliente: {e.cliente.nombre_completo}", 8)
    t.texto(f"{e.cliente.tipo_documento}: {e.cliente.numero_documento}", 8)
    t.separador()
    for a in e.articulos:
        t.texto(f"- {a.descripcion}", 7.5)
        if a.serie:
            t.texto(f"  {texto_identificador(a.tipo_identificador, a.serie)}", 7)
    t.separador()
    t.fila("Préstamo:", soles(e.capital_inicial), 9, True)
    t.fila("Interés mensual:", f"{e.tasa_interes_mensual:.2f} %")
    t.fila("Vence:", fecha(e.fecha_vencimiento), 9, True)
    t.fila("Días de gracia:", str(e.dias_gracia))
    t.fila("Desembolso:", _metodo(db, e.metodo_desembolso))
    t.separador()
    t.texto("Presente este ticket y su documento de identidad para pagar o retirar su artículo.", 7, centro=True)
    t.texto(f"Atendido por: {e.usuario.nombre_completo}", 6.5, centro=True)
    return t.generar()


def ticket_pago(db: Session, p: PagoEmpeno) -> bytes:
    e = p.empeno
    t = Ticket(db)
    t.cabecera()
    t.texto("TICKET DE PAGO", 9.5, True, True)
    t.texto(p.codigo, 11, True, True)
    t.texto(fecha(p.fecha, True), 7.5, centro=True)
    t.separador()
    t.texto(f"Empeño: {e.codigo}", 8, True)
    t.texto(f"Cliente: {e.cliente.nombre_completo}", 8)
    t.texto(f"{e.cliente.tipo_documento}: {e.cliente.numero_documento}", 8)
    t.texto(f"Operación: {TIPOS_PAGO.get(p.tipo, p.tipo)}", 8)
    t.separador()
    t.fila(f"Interés ({p.dias_cobrados} días)", soles(p.interes))
    if p.mora > 0:
        t.fila(f"Mora ({p.dias_atraso} días)", soles(p.mora))
    if p.descuento > 0:
        t.fila("Descuento", f"-{soles(p.descuento)}")
    if p.capital > 0:
        t.fila("Capital", soles(p.capital))
    t.separador()
    t.fila("TOTAL PAGADO", soles(p.total), 10, True)
    t.fila("Medio de pago", _metodo(db, p.metodo_pago))
    if p.referencia:
        t.fila("N.° operación", p.referencia)
    t.separador()
    t.fila("Capital pendiente", soles(p.capital_despues), 8.5, True)
    if p.vencimiento_nuevo:
        t.fila("Nuevo vencimiento", fecha(p.vencimiento_nuevo), 8.5, True)
    else:
        t.texto("PRÉSTAMO CANCELADO - ARTÍCULO(S) ENTREGADO(S)", 8, True, True)
    t.espacio()
    t.texto(f"Cajero: {p.usuario.nombre_completo}", 6.5, centro=True)
    return t.generar()


def reporte_caja(db: Session, s: CajaSesion, resumen: dict) -> bytes:
    t = Ticket(db)
    t.cabecera()
    t.texto("REPORTE DE CAJA", 9.5, True, True)
    t.texto(f"Sesión N.° {s.id} - {s.estado}", 8, centro=True)
    t.separador()
    t.texto(f"Cajero: {s.usuario.nombre_completo}", 8)
    t.texto(f"Sucursal: {s.sucursal.nombre}", 8)
    t.fila("Apertura", fecha(s.fecha_apertura, True))
    t.fila("Cierre", fecha(s.fecha_cierre, True))
    t.separador()
    t.fila("Monto de apertura", soles(Decimal(resumen["monto_apertura"])))
    for m in resumen["por_metodo"]:
        t.texto(m["nombre"], 8, True)
        t.fila("  Ingresos", soles(Decimal(m["ingresos"])))
        t.fila("  Egresos", soles(Decimal(m["egresos"])))
    t.separador()
    t.fila("Total ingresos", soles(Decimal(resumen["total_ingresos"])), 8.5, True)
    t.fila("Total egresos", soles(Decimal(resumen["total_egresos"])), 8.5, True)
    t.fila("Efectivo esperado", soles(Decimal(resumen["efectivo_esperado"])), 9, True)
    if s.estado == "CERRADA":
        t.fila("Efectivo contado", soles(s.efectivo_contado), 9, True)
        t.fila("Diferencia efectivo", soles(s.diferencia), 9, True)
        if s.arqueo_metodos:
            t.separador()
            t.texto("Cuadre de otros medios de pago", 8, True)
            for a in s.arqueo_metodos.values():
                t.texto(f"{a['nombre']} ({len(a.get('verificados', []))}/{a.get('operaciones', 0)} op. verificadas)", 8)
                t.fila("  Esperado", soles(Decimal(a["esperado"])))
                t.fila("  Recibido", soles(Decimal(a["contado"])))
                t.fila("  Diferencia", soles(Decimal(a["diferencia"])))
        if s.diferencia_total is not None:
            t.separador()
            t.fila("DIFERENCIA TOTAL", soles(s.diferencia_total), 10, True)
        if s.detalle_arqueo:
            t.separador()
            t.texto("Arqueo", 8, True)
            for den, cant in sorted(s.detalle_arqueo.items(), key=lambda x: -float(x[0])):
                if cant:
                    t.fila(f"  S/ {den} x {cant}", soles(Decimal(den) * cant))
        if s.observaciones_cierre:
            t.texto(f"Obs.: {s.observaciones_cierre}", 7)
    t.separador()
    t.fila("Movimientos", str(len(s.movimientos)))
    t.espacio(10)
    t.texto("______________________", 8, centro=True)
    t.texto("Firma del cajero", 7, centro=True)
    return t.generar()


# ======================================================================= préstamos
FRECUENCIAS = {"SEMANAL": "semanal", "QUINCENAL": "quincenal", "MENSUAL": "mensual"}
ESTADOS_CUOTA = {"PENDIENTE": "Pendiente", "PARCIAL": "Parcial", "PAGADA": "Pagada"}


def _tabla_articulos(e: Empeno, pequeno) -> Table:
    filas = [["#", "Descripción del bien", "Marca / Modelo", "Serie / IMEI / Placa", "Estado", "Tasación"]]
    for i, a in enumerate(e.articulos, 1):
        detalle = _x(a.descripcion) + (f"<br/><font size=7>Accesorios: {_x(a.accesorios)}</font>" if a.accesorios else "")
        filas.append([
            str(i), Paragraph(detalle, pequeno), Paragraph(_x(" ".join(v for v in [a.marca, a.modelo] if v)) or "-", pequeno),
            Paragraph(_x(texto_identificador(a.tipo_identificador, a.serie)) or "-", pequeno), a.estado_conservacion.capitalize(), soles(a.valor_tasacion),
        ])
    filas.append(["", "", "", "", "Total", soles(e.valor_tasacion)])
    articulos = Table(filas, colWidths=[7 * mm, 57 * mm, 32 * mm, 40 * mm, 16 * mm, 22 * mm], repeatRows=1)
    articulos.setStyle(TableStyle([
        ("FONTSIZE", (0, 0), (-1, -1), 8),
        ("BACKGROUND", (0, 0), (-1, 0), VERDE),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("GRID", (0, 0), (-1, -2), 0.4, colors.grey),
        ("ALIGN", (-1, 0), (-1, -1), "RIGHT"),
        ("FONTNAME", (-2, -1), (-1, -1), "Helvetica-Bold"),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
    ]))
    return articulos


def _firmas_con_huella(acreedor: str, c, normal) -> Table:
    # Bloque de firmas: columnas que suman exactamente el ancho útil (174 mm), con separaciones entre la firma del
    # acreedor, la del cliente y el recuadro de huella para que nada quede encimado.
    #   [acreedor 62][espacio 14][cliente 62][espacio 10][huella 26]
    huella_pie = Paragraph("<para align=center><font size=6.5 color='grey'>Huella digital<br/>(índice derecho)</font></para>",
                           normal)
    pie_firmas = Table(
        [
            ["", "", "", "", huella_pie],
            ["EL ACREEDOR", "", "EL CLIENTE", "", ""],
            [acreedor, "", c.nombre_completo, "", ""],
            ["", "", f"{c.tipo_documento} {c.numero_documento}", "", ""],
        ],
        colWidths=[62 * mm, 14 * mm, 62 * mm, 10 * mm, 26 * mm],
        rowHeights=[18 * mm, None, None, None],
    )
    pie_firmas.setStyle(TableStyle([
        ("ALIGN", (0, 0), (2, -1), "CENTER"),
        ("FONTSIZE", (0, 1), (2, -1), 8.5),
        ("FONTNAME", (0, 1), (2, 1), "Helvetica-Bold"),
        ("TOPPADDING", (0, 1), (2, -1), 1),
        ("BOTTOMPADDING", (0, 1), (2, -1), 1),
        # Líneas de firma sobre los títulos (más limpias que los guiones bajos)
        ("LINEABOVE", (0, 1), (0, 1), 0.7, colors.black),
        ("LINEABOVE", (2, 1), (2, 1), 0.7, colors.black),
        # Recuadro de huella: ocupa todo el alto del bloque, con su leyenda abajo
        ("SPAN", (4, 0), (4, -1)),
        ("BOX", (4, 0), (4, -1), 0.6, colors.grey),
        ("VALIGN", (4, 0), (4, -1), "BOTTOM"),
        ("BOTTOMPADDING", (4, 0), (4, -1), 3),
    ]))
    return pie_firmas


def _x(v) -> str:
    return escape(str(v)) if v else ""


def _estilos():
    base = getSampleStyleSheet()["Normal"]
    normal = ParagraphStyle("n", parent=base, fontSize=8.6, leading=11.2, alignment=TA_JUSTIFY)
    return {
        "normal": normal,
        "pequeno": ParagraphStyle("p", parent=normal, fontSize=7.8, leading=10),
        "titulo": ParagraphStyle("t", parent=normal, fontSize=12, leading=15, alignment=TA_CENTER,
                                 fontName="Helvetica-Bold", textColor=VERDE),
        "sub": ParagraphStyle("s", parent=normal, fontName="Helvetica-Bold", fontSize=9, spaceBefore=6, spaceAfter=3),
    }


def _cabecera_a4(empresa: Empresa, sucursal, etiqueta: str, codigo: str, cuando, atendido: str, est) -> Table:
    datos = "<br/>".join(v for v in [
        f"<b>{_x(empresa.razon_social)}</b>",
        f"RUC {_x(empresa.ruc)}" if empresa.ruc else None,
        _x(empresa.direccion),
        f"Sucursal: {_x(sucursal.nombre)}",
        f"Tel. {_x(empresa.telefono)}" if empresa.telefono else None,
    ] if v)
    t = Table(
        [[Image(str(LOGO), width=42 * mm, height=28 * mm), Paragraph(datos, est["normal"]),
          Paragraph(f"<para align=center><font size=8>{etiqueta}</font><br/><b><font size=11>{_x(codigo)}</font></b>"
                    f"<br/><font size=8>{cuando}</font><br/><font size=7 color='grey'>{_x(atendido)}</font></para>",
                    est["normal"])]],
        colWidths=[46 * mm, 74 * mm, 54 * mm],
    )
    t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("BOX", (2, 0), (2, 0), 1, VERDE)]))
    return t


def _tabla_cliente(c, est) -> Table:
    direccion = ", ".join(v for v in [c.direccion, c.distrito, c.provincia] if v) or "-"
    t = Table(
        [["Cliente:", c.nombre_completo, f"{c.tipo_documento}:", c.numero_documento],
         ["Dirección:", Paragraph(_x(direccion), est["pequeno"]), "Teléfono:", c.telefono or "-"]],
        colWidths=[20 * mm, 92 * mm, 22 * mm, 40 * mm],
    )
    t.setStyle(TableStyle([
        ("FONTSIZE", (0, 0), (-1, -1), 8.5), ("FONTNAME", (0, 0), (0, -1), "Helvetica-Bold"),
        ("FONTNAME", (2, 0), (2, -1), "Helvetica-Bold"), ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("BOX", (0, 0), (-1, -1), 0.5, colors.grey), ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#f4faf4")),
    ]))
    return t


def _tabla_cuotas(filas: list[list], con_estado: bool, con_total: bool = True) -> Table:
    encabezado = ["N.°", "Vencimiento", "Capital", "Interés", "Cuota", "Saldo"]
    anchos = [12 * mm, 28 * mm, 30 * mm, 28 * mm, 30 * mm, 30 * mm]
    if con_estado:
        encabezado += ["Estado"]
        anchos = [10 * mm, 22 * mm, 24 * mm, 22 * mm, 24 * mm, 24 * mm, 48 * mm]
    t = Table([encabezado] + filas, colWidths=anchos, repeatRows=1)
    estilo = [
        ("FONTSIZE", (0, 0), (-1, -1), 8), ("BACKGROUND", (0, 0), (-1, 0), VERDE),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white), ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("GRID", (0, 0), (-1, -1), 0.3, colors.grey), ("ALIGN", (2, 0), (5, -1), "RIGHT"),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f7f7f7")]),
    ]
    if con_total:
        estilo.append(("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold"))
    t.setStyle(TableStyle(estilo))
    return t


def contrato_prestamo(db: Session, p) -> bytes:
    from app.services.amortizacion import tcea_aproximada

    empresa = db.get(Empresa, 1)
    c = p.cliente
    est = _estilos()
    buffer = BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=14 * mm,
                            bottomMargin=16 * mm, title=f"Contrato {p.codigo}", author=empresa.nombre_comercial)
    frec = FRECUENCIAS[p.frecuencia]
    total = p.monto + p.total_intereses
    condiciones = Table([
        ["Monto del préstamo", soles(p.monto), "Fecha de desembolso", fecha(p.fecha_desembolso)],
        ["Tasa de interés mensual", f"{p.tasa_interes_mensual:.2f} %", "TCEA (sin comisiones ni seguros)",
         f"{tcea_aproximada(p.tasa_interes_mensual):.2f} %"],
        ["N.° de cuotas", f"{p.numero_cuotas} ({frec}es)", "Cuota", soles(p.cuota_referencial)],
        ["Total de intereses", soles(p.total_intereses), "Total a pagar", soles(total)],
        ["Mora diaria (sobre lo vencido)", f"{p.tasa_mora_diaria:.3f} %", "Días de tolerancia", f"{p.dias_gracia_mora}"],
    ], colWidths=[44 * mm, 43 * mm, 50 * mm, 37 * mm])
    condiciones.setStyle(TableStyle([
        ("FONTSIZE", (0, 0), (-1, -1), 8.5), ("FONTNAME", (1, 0), (1, -1), "Helvetica-Bold"),
        ("FONTNAME", (3, 0), (3, -1), "Helvetica-Bold"), ("GRID", (0, 0), (-1, -1), 0.4, colors.grey),
        ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#f4faf4")),
        ("BACKGROUND", (2, 0), (2, -1), colors.HexColor("#f4faf4")),
    ]))

    filas = [[str(q.numero), fecha(q.fecha_vencimiento), soles(q.capital), soles(q.interes), soles(q.monto),
              soles(q.saldo_despues)] for q in p.cuotas]
    filas.append(["", "Total", soles(p.monto), soles(p.total_intereses), soles(total), ""])

    if p.tipo_garantia == "AVAL":
        garantia = "El préstamo cuenta con el aval solidario de: " + "; ".join(
            f"{_x(a.nombre)} ({a.tipo_documento} {_x(a.numero_documento)})" for a in p.avales) + "."
    elif p.tipo_garantia == "GARANTIA":
        garantia = (f"EL CLIENTE constituye como garantía: {_x(p.descripcion_garantia)}"
                    + (f", valorizada en {soles(p.valor_garantia)}" if p.valor_garantia else "") + ".")
    else:
        garantia = "El préstamo se otorga sin garantía real."
    clausulas = [
        f"<b>PRIMERA (Objeto).</b> {_x(empresa.razon_social)}, en adelante EL ACREEDOR, otorga a EL CLIENTE un "
        f"préstamo de <b>{soles(p.monto)}</b>, que EL CLIENTE declara recibir a su satisfacción"
        + (f", destinado a {_x(p.proposito)}" if p.proposito else "") + ".",
        f"<b>SEGUNDA (Forma de pago).</b> EL CLIENTE pagará el préstamo en {p.numero_cuotas} cuotas {frec}es según el "
        "cronograma de este contrato. Los pagos se aplican primero a la mora, luego a los intereses y finalmente al "
        "capital de la cuota más antigua.",
        f"<b>TERCERA (Intereses y mora).</b> El préstamo genera un interés compensatorio de "
        f"{p.tasa_interes_mensual:.2f} % mensual. Si una cuota no se paga a su vencimiento, pasados "
        f"{p.dias_gracia_mora} días de tolerancia se genera una mora de {p.tasa_mora_diaria:.3f} % diario sobre el "
        "monto vencido, por cada día de atraso.",
        "<b>CUARTA (Pagos anticipados).</b> EL CLIENTE puede adelantar cuotas o cancelar el préstamo en cualquier "
        "momento. En la cancelación anticipada solo se cobran los intereses devengados hasta la fecha de pago.",
        f"<b>QUINTA (Garantía).</b> {garantia}",
        "<b>SEXTA (Incumplimiento).</b> El atraso en el pago faculta a EL ACREEDOR a realizar gestiones de cobranza, "
        "dar por vencidas todas las cuotas pendientes y exigir el pago total de la deuda"
        + (", así como a ejecutar la garantía o requerir el pago a los avales" if p.tipo_garantia != "SIN_GARANTIA"
           else "") + ".",
        "<b>SÉPTIMA (Datos personales).</b> EL CLIENTE autoriza el tratamiento de sus datos personales para la "
        "gestión de este contrato, el envío de recordatorios de pago por teléfono, WhatsApp o correo y el "
        "cumplimiento de obligaciones legales, conforme a la Ley N.° 29733.",
    ]

    columnas = [("EL ACREEDOR", empresa.nombre_comercial),
                ("EL CLIENTE", f"{c.nombre_completo}\n{c.tipo_documento} {c.numero_documento}")]
    columnas += [("AVAL", f"{a.nombre}\n{a.tipo_documento} {a.numero_documento}") for a in p.avales]
    ancho = 174 * mm / len(columnas)
    firmas = Table(
        [[""] * len(columnas), ["_" * 26] * len(columnas), [t for t, _ in columnas], [n for _, n in columnas]],
        colWidths=[ancho] * len(columnas), rowHeights=[14 * mm, None, None, None],
    )
    firmas.setStyle(TableStyle([("ALIGN", (0, 0), (-1, -1), "CENTER"), ("FONTSIZE", (0, 0), (-1, -1), 8),
                                ("FONTNAME", (0, 2), (-1, 2), "Helvetica-Bold")]))

    historia = [
        _cabecera_a4(empresa, p.sucursal, "CONTRATO N°", p.codigo, fecha(p.fecha_desembolso),
                     f"Atendido por: {p.usuario.nombre_completo}", est),
        Spacer(1, 5 * mm), Paragraph("CONTRATO DE PRÉSTAMO DE DINERO", est["titulo"]), Spacer(1, 4 * mm),
        _tabla_cliente(c, est), Paragraph("Condiciones del préstamo", est["sub"]), condiciones,
        Paragraph("Cláusulas", est["sub"]),
    ]
    historia += [Paragraph(t, est["normal"]) for t in clausulas]
    historia += [Paragraph("Cronograma de pagos", est["sub"]), _tabla_cuotas(filas, False), Spacer(1, 3 * mm),
                 KeepTogether([Paragraph("Ambas partes firman en señal de conformidad, en dos ejemplares.",
                                         est["normal"]), Spacer(1, 2 * mm), firmas])]
    doc.build(historia)
    return buffer.getvalue()


def cronograma_prestamo(db: Session, p, salida) -> bytes:
    """Cronograma con el estado actual de cada cuota (o la propuesta si aún no se desembolsa)."""
    from app.core.tiempo import ahora

    empresa = db.get(Empresa, 1)
    est = _estilos()
    buffer = BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=14 * mm,
                            bottomMargin=16 * mm, title=f"Cronograma {p.codigo}")
    if salida.cronograma:
        filas = []
        for q in salida.cronograma:
            estado = ESTADOS_CUOTA.get(q.estado, q.estado)
            if q.estado == "PAGADA" and q.fecha_pago:
                estado = f"Pagada {fecha(q.fecha_pago)}"
            elif q.dias_atraso:
                estado = f"Vencida {q.dias_atraso} d" + (f", mora {soles(q.mora)}" if q.mora else "")
            filas.append([str(q.numero), fecha(q.fecha_vencimiento), soles(q.capital), soles(q.interes),
                          soles(q.monto), soles(q.saldo_despues), estado])
        tabla = _tabla_cuotas(filas, True, con_total=False)
    else:
        filas = [[str(q.numero), fecha(q.fecha_vencimiento), soles(q.capital), soles(q.interes), soles(q.monto),
                  soles(q.saldo_despues)] for q in salida.cronograma_propuesto]
        tabla = _tabla_cuotas(filas, False, con_total=False)
    resumen = (f"Préstamo {soles(p.monto)} · {p.numero_cuotas} cuotas {FRECUENCIAS[p.frecuencia]}es · "
               f"interés {p.tasa_interes_mensual:.2f} % mensual · estado: {p.estado.lower()}")
    if salida.deuda:
        d = salida.deuda
        resumen += (f"<br/>Saldo de capital: <b>{soles(d.saldo_capital)}</b> · Vencido hoy: "
                    f"<b>{soles(d.total_vencido)}</b> · Para cancelar hoy: <b>{soles(d.total_cancelacion)}</b>")
    historia = [
        _cabecera_a4(empresa, p.sucursal, "PRÉSTAMO N°", p.codigo, fecha(ahora(), True), "", est),
        Spacer(1, 5 * mm), Paragraph("CRONOGRAMA DE PAGOS", est["titulo"]), Spacer(1, 4 * mm),
        _tabla_cliente(p.cliente, est), Spacer(1, 3 * mm), Paragraph(resumen, est["normal"]), Spacer(1, 3 * mm),
        tabla,
    ]
    if not salida.cronograma:
        historia.append(Paragraph("Cronograma referencial: las fechas definitivas se fijan al desembolsar.",
                                  est["pequeno"]))
    doc.build(historia)
    return buffer.getvalue()


def ticket_pago_prestamo(db: Session, pago, deuda) -> bytes:
    p = pago.prestamo
    t = Ticket(db)
    t.cabecera()
    t.texto("TICKET DE PAGO - PRÉSTAMO", 9.5, True, True)
    t.texto(pago.codigo, 11, True, True)
    t.texto(fecha(pago.fecha, True), 7.5, centro=True)
    t.separador()
    t.texto(f"Préstamo: {p.codigo}", 8, True)
    t.texto(f"Cliente: {p.cliente.nombre_completo}", 8)
    t.texto(f"{p.cliente.tipo_documento}: {p.cliente.numero_documento}", 8)
    t.texto("Operación: " + ("Cancelación anticipada" if pago.tipo == "CANCELACION" else "Pago de cuota(s)"), 8)
    t.separador()
    for fila in pago.detalle:
        monto = sum(Decimal(fila[k]) for k in ("mora", "interes", "capital"))
        t.fila(f"Cuota {fila['cuota']}", soles(monto))
    t.separador()
    if pago.aplicado_mora > 0:
        t.fila("Mora", soles(pago.aplicado_mora))
    t.fila("Interés", soles(pago.aplicado_interes))
    t.fila("Capital", soles(pago.aplicado_capital))
    if pago.descuento_mora > 0:
        t.fila("Mora condonada", soles(pago.descuento_mora))
    if pago.interes_no_devengado > 0:
        t.fila("Interés no cobrado", soles(pago.interes_no_devengado))
    t.separador()
    t.fila("TOTAL PAGADO", soles(pago.total), 10, True)
    t.fila("Medio de pago", _metodo(db, pago.metodo_pago))
    if pago.referencia:
        t.fila("N.° operación", pago.referencia)
    t.separador()
    t.fila("Saldo de capital", soles(pago.saldo_capital_despues), 8.5, True)
    if pago.saldo_capital_despues > 0 and deuda.proxima_fecha:
        t.fila("Próxima cuota", fecha(deuda.proxima_fecha), 8.5, True)
        t.fila("Monto", soles(deuda.proxima_monto))
    elif pago.saldo_capital_despues == 0:
        t.texto("PRÉSTAMO CANCELADO", 9, True, True)
    t.espacio()
    t.texto(f"Cajero: {pago.usuario.nombre_completo}", 6.5, centro=True)
    return t.generar()


# ======================================================================= ventas, apartados, compras
def ticket_venta(db: Session, v) -> bytes:
    t = Ticket(db)
    t.cabecera()
    t.texto("NOTA DE VENTA", 9.5, True, True)
    t.texto(v.codigo, 11, True, True)
    t.texto(fecha(v.fecha, True), 7.5, centro=True)
    if v.estado == "ANULADA":
        t.texto("*** ANULADA ***", 10, True, True)
    t.separador()
    if v.cliente:
        t.texto(f"Cliente: {v.cliente.nombre_completo}", 8)
        t.texto(f"{v.cliente.tipo_documento}: {v.cliente.numero_documento}", 8)
    else:
        t.texto("Cliente: varios", 8)
    if v.apartado_id:
        t.texto("Venta por apartado completado", 7.5)
    t.separador()
    for d in v.detalles:
        t.texto(d.descripcion, 8)
        t.fila(f"  {d.producto.codigo}", soles(d.precio))
    t.separador()
    if v.descuento > 0:
        t.fila("Subtotal", soles(v.subtotal))
        t.fila("Descuento", f"-{soles(v.descuento)}")
    if v.afectacion_igv == "EXONERADO":
        t.fila("Op. exonerada", soles(v.total))
        t.fila("IGV", soles(0))
    else:
        t.fila("Op. gravada", soles(v.total - v.igv))
        t.fila("IGV", soles(v.igv))
    t.fila("TOTAL", soles(v.total), 10, True)
    if v.metodo_pago:
        t.fila("Medio de pago", _metodo(db, v.metodo_pago))
    if v.referencia:
        t.fila("N.° operación", v.referencia)
    t.separador()
    if v.afectacion_igv == "EXONERADO":
        t.texto(igv_svc.leyenda(db, v.sucursal_id), 6.5, True, True)
    t.texto("Artículos de segundo uso: revise su estado al recibirlos.", 6.5, centro=True)
    t.texto(f"Atendido por: {v.usuario.nombre_completo}", 6.5, centro=True)
    return t.generar()


def ticket_apartado(db: Session, pago) -> bytes:
    a = pago.apartado
    t = Ticket(db)
    t.cabecera()
    t.texto("ABONO A APARTADO", 9.5, True, True)
    t.texto(pago.codigo, 11, True, True)
    t.texto(fecha(pago.fecha, True), 7.5, centro=True)
    t.separador()
    t.texto(f"Apartado: {a.codigo}", 8, True)
    t.texto(f"Cliente: {a.cliente.nombre_completo}", 8)
    t.texto(f"{a.cliente.tipo_documento}: {a.cliente.numero_documento}", 8)
    t.separador()
    for d in a.detalles:
        t.texto(d.descripcion, 8)
        t.fila(f"  {d.producto.codigo}", soles(d.precio))
    t.separador()
    t.fila("Total del apartado", soles(a.total))
    t.fila("Este abono", soles(pago.monto), 10, True)
    t.fila("Medio de pago", _metodo(db, pago.metodo_pago))
    if pago.referencia:
        t.fila("N.° operación", pago.referencia)
    t.fila("Saldo pendiente", soles(pago.saldo_despues), 9, True)
    t.separador()
    if pago.saldo_despues > 0:
        t.texto(f"Complete el pago hasta el {fecha(a.fecha_limite)} para recoger su artículo.", 7, centro=True)
    else:
        t.texto("APARTADO PAGADO - ENTREGAR ARTÍCULO(S)", 8.5, True, True)
    t.texto(f"Cajero: {pago.usuario.nombre_completo}", 6.5, centro=True)
    return t.generar()


def constancia_compra(db: Session, c) -> bytes:
    t = Ticket(db)
    t.cabecera()
    t.texto("CONSTANCIA DE COMPRA", 9.5, True, True)
    t.texto(c.codigo, 11, True, True)
    t.texto(fecha(c.fecha, True), 7.5, centro=True)
    if c.estado == "ANULADA":
        t.texto("*** ANULADA ***", 10, True, True)
    t.separador()
    t.texto(f"Vendedor: {c.cliente.nombre_completo}", 8)
    t.texto(f"{c.cliente.tipo_documento}: {c.cliente.numero_documento}", 8)
    t.separador()
    for p in c.productos:
        t.texto(p.descripcion, 8)
        if p.serie:
            t.texto(f"  {texto_identificador(p.tipo_identificador, p.serie)}", 7)
        t.fila(f"  {p.codigo}", soles(p.costo))
    t.separador()
    t.fila("TOTAL PAGADO", soles(c.total), 10, True)
    t.fila("Medio de pago", _metodo(db, c.metodo_pago))
    t.separador()
    t.texto("El vendedor declara bajo juramento ser el legítimo propietario de los artículos, que no provienen "
            "de actividad ilícita y que los transfiere libres de cargas.", 7)
    t.espacio(12)
    t.texto("______________________", 8, centro=True)
    t.texto("Firma y huella del vendedor", 7, centro=True)
    t.texto(f"Atendido por: {c.usuario.nombre_completo}", 6.5, centro=True)
    return t.generar()


def etiqueta_producto(db: Session, p) -> bytes:
    """Etiqueta de precio para pegar o colgar del artículo (ancho de la ticketera)."""
    t = Ticket(db)
    t.pie = ""
    t.texto(t.empresa.nombre_comercial, 7, True, True)
    t.texto(p.descripcion, 8.5, True, True)
    detalle = " · ".join(x for x in [p.marca, p.modelo, p.estado_conservacion.capitalize()] if x)
    if detalle:
        t.texto(detalle, 7, centro=True)
    t.espacio(1)
    t.texto(soles(p.precio_venta), 16, True, True)
    t.espacio(1)
    t.texto(p.codigo, 9, True, True)
    return t.generar()


def acta_entrega_voluntaria(db: Session, e: Empeno) -> bytes:
    """Acta que firma el cliente al dejar los bienes antes del remate (dación en pago de la deuda)."""
    empresa = db.get(Empresa, 1)
    c = e.cliente
    en = e.entrega
    est = _estilos()
    buffer = BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm,
                            topMargin=14 * mm, bottomMargin=16 * mm,
                            title=f"Acta de entrega {e.codigo}", author=empresa.nombre_comercial)

    filas = [
        ["Contrato de empeño", e.codigo, "Fecha del contrato", fecha(e.fecha)],
        ["Capital pendiente", soles(en.capital), "Interés a la fecha", soles(en.interes)],
        ["Mora a la fecha", soles(en.mora), "Deuda total que se cancela", soles(en.deuda)],
        ["Tasación de los bienes", soles(en.valor_tasacion), "Monto entregado al cliente",
         soles(en.diferencia) if en.diferencia > 0 else "Ninguno"],
    ]
    liquidacion = Table(filas, colWidths=[44 * mm, 43 * mm, 44 * mm, 43 * mm])
    liquidacion.setStyle(TableStyle([
        ("FONTSIZE", (0, 0), (-1, -1), 8.5),
        ("FONTNAME", (1, 0), (1, -1), "Helvetica-Bold"),
        ("FONTNAME", (3, 0), (3, -1), "Helvetica-Bold"),
        ("GRID", (0, 0), (-1, -1), 0.4, colors.grey),
        ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#f4faf4")),
        ("BACKGROUND", (2, 0), (2, -1), colors.HexColor("#f4faf4")),
    ]))

    acreedor = _x(empresa.razon_social)
    if en.diferencia > 0:
        diferencia = (
            f"<b>TERCERA (Monto entregado).</b> Por decisión de EL ACREEDOR, EL CLIENTE recibe en este acto la suma de "
            f"<b>{soles(en.diferencia)}</b> ({_x(_metodo(db, en.metodo_pago))}"
            + (f", op. {_x(en.referencia)}" if en.referencia else "")
            + "), que acepta como único y total pago por cualquier diferencia entre el valor de los bienes y su deuda."
        )
    else:
        diferencia = (
            "<b>TERCERA (Sin monto adicional).</b> EL CLIENTE declara que no recibe suma alguna por esta entrega y que "
            "acepta que el valor de los bienes cubre únicamente la cancelación de su deuda."
        )
    clausulas = [
        f"<b>PRIMERA (Entrega).</b> EL CLIENTE declara que, por decisión propia y libre de toda presión, no recuperará "
        f"los bienes dejados en garantía en el contrato de empeño N.° <b>{_x(e.codigo)}</b> y los entrega en forma "
        f"voluntaria y definitiva a {acreedor}, en adelante EL ACREEDOR, antes de que venza el plazo para su remate.",
        f"<b>SEGUNDA (Cancelación de la deuda).</b> Con esta entrega queda totalmente cancelada la deuda de "
        f"<b>{soles(en.deuda)}</b> (capital, intereses y mora a la fecha). EL CLIENTE no adeuda suma alguna por este "
        "contrato y EL ACREEDOR queda facultado para disponer libremente de los bienes, mediante su venta o remate.",
        diferencia,
        "<b>CUARTA (Conformidad).</b> EL CLIENTE renuncia a reclamar la devolución de los bienes o cualquier pago "
        "adicional por ellos, y declara haber leído esta acta y estar conforme con su contenido.",
    ]

    historia = [
        _cabecera_a4(empresa, e.sucursal, "ACTA DE ENTREGA", e.codigo, fecha(en.fecha, True),
                     f"Atendido por: {en.usuario.nombre_completo}", est),
        Spacer(1, 5 * mm),
        Paragraph("ACTA DE ENTREGA VOLUNTARIA DE BIENES EN GARANTÍA", est["titulo"]), Spacer(1, 4 * mm),
        _tabla_cliente(c, est),
        Paragraph("Bienes que se entregan", est["sub"]), _tabla_articulos(e, est["pequeno"]),
        Paragraph("Liquidación a la fecha de entrega", est["sub"]), liquidacion,
        Paragraph("Declaraciones", est["sub"]),
    ]
    historia += [Paragraph(t, est["normal"]) for t in clausulas]
    historia += [Paragraph(f"<b>Motivo declarado:</b> {_x(en.motivo)}", est["normal"])]
    if en.autorizado_por:
        historia += [Paragraph(f"<font color='grey'>Autorizado por: {_x(en.autorizado_por.nombre_completo)}</font>",
                               est["pequeno"])]
    historia += [
        Spacer(1, 3 * mm),
        KeepTogether([Paragraph("Ambas partes firman en señal de conformidad, en dos ejemplares, en la fecha indicada.",
                                est["normal"]), Spacer(1, 2 * mm),
                      _firmas_con_huella(empresa.nombre_comercial, c, est["normal"])]),
    ]
    doc.build(historia)
    return buffer.getvalue()


def declaracion_jurada_origen(db: Session, e: Empeno) -> bytes:
    """Declaración jurada de origen lícito de los bienes: el cliente la firma junto con el contrato de empeño."""
    empresa = db.get(Empresa, 1)
    c = e.cliente
    est = _estilos()
    buffer = BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm,
                            topMargin=14 * mm, bottomMargin=16 * mm,
                            title=f"Declaración jurada {e.codigo}", author=empresa.nombre_comercial)

    # Bienes con columnas en blanco para que el cliente indique a mano cómo los adquirió
    filas = [["#", "Descripción del bien", "Serie / IMEI / Placa", "Forma de adquisición*", "¿Comprobante?"]]
    for i, a in enumerate(e.articulos, 1):
        nombre = " ".join(v for v in [a.descripcion, a.marca, a.modelo] if v)
        filas.append([str(i), Paragraph(_x(nombre), est["pequeno"]),
                      Paragraph(_x(texto_identificador(a.tipo_identificador, a.serie)) or "-", est["pequeno"]),
                      "", "Sí  /  No"])
    bienes = Table(filas, colWidths=[7 * mm, 62 * mm, 35 * mm, 44 * mm, 26 * mm], repeatRows=1)
    bienes.setStyle(TableStyle([
        ("FONTSIZE", (0, 0), (-1, -1), 8),
        ("BACKGROUND", (0, 0), (-1, 0), VERDE),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("GRID", (0, 0), (-1, -1), 0.4, colors.grey),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("ALIGN", (-1, 1), (-1, -1), "CENTER"),
        ("TOPPADDING", (0, 1), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 1), (-1, -1), 5),
    ]))

    direccion = ", ".join(v for v in [c.direccion, c.distrito, c.provincia] if v)
    acreedor = _x(empresa.razon_social)
    declaraciones = [
        "<b>PRIMERO.</b> Que soy el único y legítimo propietario de los bienes descritos, o que cuento con la "
        "autorización de su propietario para darlos en garantía.",
        "<b>SEGUNDO.</b> Que los bienes han sido adquiridos de forma lícita (compra, regalo, herencia u otro título "
        "legítimo) y que no provienen de robo, hurto, apropiación ilícita, contrabando ni de ninguna otra actividad "
        "ilícita.",
        "<b>TERCERO.</b> Que los bienes no están embargados, prendados, reportados como robados o perdidos, ni sujetos a "
        "ningún proceso judicial, y que sobre ellos no existe deuda, gravamen ni reclamo de terceros.",
        f"<b>CUARTO.</b> Que entrego estos bienes en garantía del contrato de empeño N.° <b>{_x(e.codigo)}</b> "
        f"celebrado con {acreedor}, y autorizo que se verifique su procedencia ante las autoridades competentes.",
        "<b>QUINTO.</b> Que, si se comprobara que los bienes tienen procedencia ilícita o que lo declarado es falso, "
        f"asumo toda la responsabilidad civil y penal que corresponda, libero de toda responsabilidad a {acreedor}, me "
        "obligo a pagar de inmediato la deuda del contrato y acepto que los bienes sean puestos a disposición de la "
        "autoridad.",
    ]

    historia = [
        _cabecera_a4(empresa, e.sucursal, "DECLARACIÓN JURADA", e.codigo, fecha(e.fecha, True),
                     f"Atendido por: {e.usuario.nombre_completo}", est),
        Spacer(1, 5 * mm),
        Paragraph("DECLARACIÓN JURADA DE ORIGEN LÍCITO DE BIENES", est["titulo"]), Spacer(1, 4 * mm),
        Paragraph(
            f"Yo, <b>{_x(c.nombre_completo)}</b>, identificado(a) con {_x(c.tipo_documento)} "
            f"N.° <b>{_x(c.numero_documento)}</b>"
            + (f", con domicilio en {_x(direccion)}" if direccion else "")
            + ", <b>DECLARO BAJO JURAMENTO</b> respecto de los siguientes bienes:", est["normal"]),
        Spacer(1, 3 * mm), bienes,
        Paragraph("<font size=7 color='grey'>* Ej.: compra en tienda, compra a particular, regalo, herencia. Complete "
                  "a mano antes de firmar.</font>", est["pequeno"]),
        Paragraph("Declaro", est["sub"]),
    ]
    historia += [Paragraph(t, est["normal"]) for t in declaraciones]
    historia += [
        Spacer(1, 2 * mm),
        Paragraph("Formulo la presente declaración conforme al principio de presunción de veracidad, sabiendo que "
                  "declarar falsamente puede constituir delito contra la fe pública y que adquirir u ocultar bienes de "
                  "procedencia ilícita constituye delito de receptación, conforme al Código Penal.", est["normal"]),
        Spacer(1, 3 * mm),
        KeepTogether([
            Paragraph(f"{_x(e.sucursal.nombre)}, {fecha(e.fecha)}.", est["normal"]), Spacer(1, 2 * mm),
            _firma_declarante(c, est["normal"]),
        ]),
    ]
    doc.build(historia)
    return buffer.getvalue()


def _firma_declarante(c, normal, rol: str = "EL DECLARANTE") -> Table:
    """Firma del declarante con su recuadro de huella (solo firma el cliente)."""
    huella = Paragraph("<para align=center><font size=6.5 color='grey'>Huella digital<br/>(índice derecho)</font></para>",
                       normal)
    t = Table(
        [["", "", huella], [rol, "", ""], [c.nombre_completo, "", ""],
         [f"{c.tipo_documento} {c.numero_documento}", "", ""]],
        colWidths=[76 * mm, 72 * mm, 26 * mm], rowHeights=[18 * mm, None, None, None],
    )
    t.setStyle(TableStyle([
        ("ALIGN", (0, 0), (0, -1), "CENTER"),
        ("FONTSIZE", (0, 1), (0, -1), 8.5),
        ("FONTNAME", (0, 1), (0, 1), "Helvetica-Bold"),
        ("TOPPADDING", (0, 1), (0, -1), 1),
        ("BOTTOMPADDING", (0, 1), (0, -1), 1),
        ("LINEABOVE", (0, 1), (0, 1), 0.7, colors.black),
        ("SPAN", (2, 0), (2, -1)),
        ("BOX", (2, 0), (2, -1), 0.6, colors.grey),
        ("VALIGN", (2, 0), (2, -1), "BOTTOM"),
        ("BOTTOMPADDING", (2, 0), (2, -1), 3),
    ]))
    return t


def declaracion_jurada_prestamo(db: Session, p) -> bytes:
    """Declaración jurada de ingresos, origen de fondos y destino del préstamo: se firma junto con el contrato."""
    empresa = db.get(Empresa, 1)
    c = p.cliente
    est = _estilos()
    buffer = BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm,
                            topMargin=14 * mm, bottomMargin=16 * mm,
                            title=f"Declaración jurada {p.codigo}", author=empresa.nombre_comercial)

    no_declarado = "No declarado"
    filas = [
        ["Monto del préstamo", soles(p.monto), "N.° de cuotas", f"{p.numero_cuotas} ({FRECUENCIAS[p.frecuencia]}es)"],
        ["Ingreso mensual", soles(p.ingreso_mensual) if p.ingreso_mensual else no_declarado,
         "Gastos mensuales", soles(p.gastos_mensuales) if p.gastos_mensuales else no_declarado],
        ["Destino del préstamo", Paragraph(_x(p.proposito) or "-", est["pequeno"]), "", ""],
    ]
    if p.tipo_garantia == "GARANTIA":
        valor = f" (valor declarado {soles(p.valor_garantia)})" if p.valor_garantia else ""
        filas.append(["Bien en garantía", Paragraph(_x(p.descripcion_garantia) + valor, est["pequeno"]), "", ""])
    datos = Table(filas, colWidths=[38 * mm, 49 * mm, 38 * mm, 49 * mm])
    estilo = [
        ("FONTSIZE", (0, 0), (-1, -1), 8.5),
        ("FONTNAME", (1, 0), (1, 1), "Helvetica-Bold"),
        ("FONTNAME", (3, 0), (3, 1), "Helvetica-Bold"),
        ("GRID", (0, 0), (-1, -1), 0.4, colors.grey),
        ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#f4faf4")),
        ("BACKGROUND", (2, 0), (2, 1), colors.HexColor("#f4faf4")),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
    ]
    estilo += [("SPAN", (1, i), (3, i)) for i in range(2, len(filas))]
    datos.setStyle(TableStyle(estilo))

    acreedor = _x(empresa.razon_social)
    destino = f"a <b>{_x(p.proposito)}</b>" if p.proposito else "a fines lícitos"
    declaraciones = [
        "<b>PRIMERO.</b> Que la información que he proporcionado para la evaluación de este préstamo, incluidos mis "
        "ingresos, gastos, domicilio y datos de contacto, es verdadera y está completa.",
        f"<b>SEGUNDO.</b> Que el dinero del préstamo N.° <b>{_x(p.codigo)}</b> otorgado por {acreedor} se destinará "
        f"{destino} y no será utilizado en actividades ilícitas ni en favor de terceros que las realicen.",
        "<b>TERCERO.</b> Que los fondos con los que pagaré las cuotas provienen de actividades lícitas y no están "
        "relacionados con lavado de activos, financiamiento del terrorismo ni otros delitos.",
    ]
    numero = "CUARTO"
    if p.tipo_garantia == "GARANTIA":
        declaraciones.append(
            "<b>CUARTO.</b> Que el bien ofrecido en garantía es de mi propiedad o cuento con la autorización de su "
            "propietario, que fue adquirido de forma lícita y que no está embargado, prendado ni reportado como robado.")
        numero = "QUINTO"
    declaraciones.append(
        f"<b>{numero}.</b> Que autorizo a {acreedor} a verificar la información declarada y que, si se comprobara que "
        "es falsa, el acreedor podrá dar por vencidas todas las cuotas y exigir el pago inmediato de la deuda, sin "
        "perjuicio de las acciones civiles y penales que correspondan.")

    direccion = ", ".join(v for v in [c.direccion, c.distrito, c.provincia] if v)
    historia = [
        _cabecera_a4(empresa, p.sucursal, "DECLARACIÓN JURADA", p.codigo, fecha(p.fecha_desembolso),
                     f"Atendido por: {p.usuario.nombre_completo}", est),
        Spacer(1, 5 * mm),
        Paragraph("DECLARACIÓN JURADA DE INGRESOS, ORIGEN DE FONDOS Y DESTINO DEL PRÉSTAMO", est["titulo"]),
        Spacer(1, 4 * mm),
        Paragraph(
            f"Yo, <b>{_x(c.nombre_completo)}</b>, identificado(a) con {_x(c.tipo_documento)} "
            f"N.° <b>{_x(c.numero_documento)}</b>"
            + (f", con domicilio en {_x(direccion)}" if direccion else "")
            + ", en mi calidad de cliente, <b>DECLARO BAJO JURAMENTO</b> lo siguiente, respecto del préstamo:",
            est["normal"]),
        Spacer(1, 3 * mm), datos,
        Paragraph("Declaro", est["sub"]),
    ]
    historia += [Paragraph(t, est["normal"]) for t in declaraciones]
    historia += [
        Spacer(1, 2 * mm),
        Paragraph("Formulo la presente declaración conforme al principio de presunción de veracidad, sabiendo que "
                  "declarar falsamente puede constituir delito contra la fe pública conforme al Código Penal.",
                  est["normal"]),
        Spacer(1, 3 * mm),
        KeepTogether([
            Paragraph(f"{_x(p.sucursal.nombre)}, {fecha(p.fecha_desembolso)}.", est["normal"]), Spacer(1, 2 * mm),
            _firma_declarante(c, est["normal"]),
        ]),
    ]
    doc.build(historia)
    return buffer.getvalue()


def declaracion_jurada_compra(db: Session, c) -> bytes:
    """Declaración jurada de origen lícito que firma quien nos vende sus artículos (compra a particulares)."""
    from app.models import Sucursal

    empresa = db.get(Empresa, 1)
    sucursal = db.get(Sucursal, c.sucursal_id)
    v = c.cliente
    est = _estilos()
    buffer = BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm,
                            topMargin=14 * mm, bottomMargin=16 * mm,
                            title=f"Declaración jurada {c.codigo}", author=empresa.nombre_comercial)

    filas = [["#", "Descripción del artículo", "Serie / IMEI / Placa", "Estado", "Forma de adquisición*", "Precio"]]
    for i, a in enumerate(c.productos, 1):
        nombre = " ".join(x for x in [a.descripcion, a.marca, a.modelo] if x)
        filas.append([str(i), Paragraph(_x(nombre), est["pequeno"]),
                      Paragraph(_x(texto_identificador(a.tipo_identificador, a.serie)) or "-", est["pequeno"]),
                      a.estado_conservacion.capitalize(), "", soles(a.costo)])
    filas.append(["", "", "", "", "Total", soles(c.total)])
    bienes = Table(filas, colWidths=[7 * mm, 58 * mm, 33 * mm, 18 * mm, 36 * mm, 22 * mm], repeatRows=1)
    bienes.setStyle(TableStyle([
        ("FONTSIZE", (0, 0), (-1, -1), 8),
        ("BACKGROUND", (0, 0), (-1, 0), VERDE),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("GRID", (0, 0), (-1, -2), 0.4, colors.grey),
        ("ALIGN", (-1, 0), (-1, -1), "RIGHT"),
        ("FONTNAME", (-2, -1), (-1, -1), "Helvetica-Bold"),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 1), (-1, -2), 5),
        ("BOTTOMPADDING", (0, 1), (-1, -2), 5),
    ]))

    comprador = _x(empresa.razon_social)
    direccion = ", ".join(x for x in [v.direccion, v.distrito, v.provincia] if x)
    pago = _x(_metodo(db, c.metodo_pago)) + (f", op. {_x(c.referencia)}" if c.referencia else "")
    declaraciones = [
        "<b>PRIMERO.</b> Que soy el único y legítimo propietario de los artículos descritos y que tengo plena capacidad "
        "para venderlos.",
        "<b>SEGUNDO.</b> Que los artículos fueron adquiridos de forma lícita (compra, regalo, herencia u otro título "
        "legítimo) y que no provienen de robo, hurto, apropiación ilícita, contrabando ni de ninguna otra actividad "
        "ilícita.",
        "<b>TERCERO.</b> Que los artículos no están embargados, prendados, reportados como robados o perdidos, ni sujetos "
        "a proceso judicial, y que sobre ellos no existe deuda, gravamen ni reclamo de terceros.",
        f"<b>CUARTO.</b> Que vendo y transfiero en forma definitiva la propiedad de los artículos a {comprador}, por el "
        f"precio total de <b>{soles(c.total)}</b>, que declaro haber recibido a mi entera satisfacción ({pago}), según "
        f"la compra N.° <b>{_x(c.codigo)}</b>.",
        f"<b>QUINTO.</b> Que, si se comprobara que los artículos tienen procedencia ilícita o que lo declarado es falso, "
        f"asumo toda la responsabilidad civil y penal que corresponda, libero de toda responsabilidad a {comprador}, me "
        "obligo a devolver de inmediato el precio recibido y acepto que los artículos sean puestos a disposición de la "
        "autoridad.",
    ]

    historia = [
        _cabecera_a4(empresa, sucursal, "DECLARACIÓN JURADA", c.codigo, fecha(c.fecha, True),
                     f"Atendido por: {c.usuario.nombre_completo}", est),
        Spacer(1, 5 * mm),
        Paragraph("DECLARACIÓN JURADA DE ORIGEN LÍCITO DE BIENES VENDIDOS", est["titulo"]), Spacer(1, 4 * mm),
        Paragraph(
            f"Yo, <b>{_x(v.nombre_completo)}</b>, identificado(a) con {_x(v.tipo_documento)} "
            f"N.° <b>{_x(v.numero_documento)}</b>"
            + (f", con domicilio en {_x(direccion)}" if direccion else "")
            + ", en mi calidad de vendedor, <b>DECLARO BAJO JURAMENTO</b> respecto de los siguientes artículos:",
            est["normal"]),
        Spacer(1, 3 * mm), bienes,
        Paragraph("<font size=7 color='grey'>* Ej.: compra en tienda, compra a particular, regalo, herencia. Complete "
                  "a mano antes de firmar.</font>", est["pequeno"]),
        Paragraph("Declaro", est["sub"]),
    ]
    historia += [Paragraph(t, est["normal"]) for t in declaraciones]
    if c.estado == "ANULADA":
        historia += [Spacer(1, 2 * mm), Paragraph(
            f"<font color='#b91c1c'><b>COMPRA ANULADA.</b> {_x(c.motivo_anulacion)}</font>", est["normal"])]
    historia += [
        Spacer(1, 2 * mm),
        Paragraph("Formulo la presente declaración conforme al principio de presunción de veracidad, sabiendo que "
                  "declarar falsamente puede constituir delito contra la fe pública y que vender bienes de procedencia "
                  "ilícita puede constituir delito de receptación, conforme al Código Penal.", est["normal"]),
        Spacer(1, 3 * mm),
        KeepTogether([
            Paragraph(f"{_x(sucursal.nombre)}, {fecha(c.fecha)}.", est["normal"]), Spacer(1, 2 * mm),
            _firma_declarante(v, est["normal"], "EL VENDEDOR"),
        ]),
    ]
    doc.build(historia)
    return buffer.getvalue()


# ======================================================================= comprobante electrónico (A4)
def _qr(texto: str, lado: float):
    from reportlab.graphics.barcode.qr import QrCodeWidget
    from reportlab.graphics.shapes import Drawing

    widget = QrCodeWidget(texto, barLevel="Q")
    x0, y0, x1, y1 = widget.getBounds()
    dibujo = Drawing(lado, lado, transform=[lado / (x1 - x0), 0, 0, lado / (y1 - y0), 0, 0])
    dibujo.add(widget)
    return dibujo


def comprobante_electronico(db: Session, comp) -> bytes:
    """Representación impresa de la boleta, factura o nota de crédito electrónica."""
    from app.models import Sucursal, Venta
    from app.services import facturacion as fact
    from app.services.sunat.letras import importe_en_letras

    empresa = db.get(Empresa, 1)
    sucursal = db.get(Sucursal, comp.sucursal_id)
    venta = db.get(Venta, comp.venta_id)
    est = _estilos()
    titulo = fact.NOMBRE_TIPO[comp.tipo].upper()
    buffer = BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=14 * mm,
                            bottomMargin=16 * mm, title=f"{titulo} {comp.numero_completo}",
                            author=empresa.nombre_comercial)

    datos = "<br/>".join(v for v in [
        f"<b>{_x(empresa.razon_social)}</b>",
        _x(empresa.nombre_comercial) if empresa.nombre_comercial != empresa.razon_social else None,
        _x(empresa.direccion),
        f"Establecimiento: {_x(sucursal.nombre)}" + (f" - {_x(sucursal.direccion)}" if sucursal.direccion else ""),
        f"Tel. {_x(empresa.telefono)}" if empresa.telefono else None,
    ] if v)
    caja = Paragraph(f"<para align=center><b>RUC {_x(empresa.ruc)}</b><br/><font size=10><b>{titulo}</b></font>"
                     f"<br/><b><font size=12>{_x(comp.numero_completo)}</font></b></para>", est["normal"])
    cabecera = Table([[Image(str(LOGO), width=40 * mm, height=27 * mm), Paragraph(datos, est["normal"]), caja]],
                     colWidths=[44 * mm, 72 * mm, 58 * mm])
    cabecera.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("BOX", (2, 0), (2, 0), 1.2, VERDE),
                                  ("TOPPADDING", (2, 0), (2, 0), 8), ("BOTTOMPADDING", (2, 0), (2, 0), 8)]))

    filas_cliente = [
        ["Fecha de emisión:", fecha(comp.fecha_emision), "Moneda:", "SOLES"],
        ["Cliente:", Paragraph(_x(comp.cliente_nombre), est["pequeno"]),
         f"{comp.cliente_tipo_documento if comp.cliente_tipo_documento != '-' else 'Doc.'}:",
         comp.cliente_numero_documento],
        ["Dirección:", Paragraph(_x(comp.cliente_direccion or "-"), est["pequeno"]), "", ""],
    ]
    if comp.tipo == "NOTA_CREDITO" and comp.referencia:
        ref = comp.referencia
        motivo = (comp.respuesta or {}).get("motivo") or ""
        filas_cliente += [
            ["Modifica a:", f"{fact.NOMBRE_TIPO[ref.tipo]} {ref.numero_completo}", "Emitido:",
             fecha(ref.fecha_emision)],
            ["Motivo:", Paragraph(_x(f"{comp.motivo_codigo} - {fact.MOTIVOS_NOTA.get(comp.motivo_codigo, '')}. "
                                     f"{motivo}"), est["pequeno"]), "", ""],
        ]
    cliente = Table(filas_cliente, colWidths=[36 * mm, 86 * mm, 18 * mm, 34 * mm])
    cliente.setStyle(TableStyle([
        ("FONTSIZE", (0, 0), (-1, -1), 8.5), ("FONTNAME", (0, 0), (0, -1), "Helvetica-Bold"),
        ("FONTNAME", (2, 0), (2, -1), "Helvetica-Bold"), ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("BOX", (0, 0), (-1, -1), 0.5, colors.grey), ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#f4faf4")),
    ]))

    exonerada = comp.exonerada > 0
    tasa = Decimal(_param(db, "igv_porcentaje", "18"))
    izquierda = ParagraphStyle("izq", parent=est["pequeno"], alignment=0)
    filas = [["Cant.", "Código", "Descripción", "Valor unit.", "Precio unit.", "Importe"]]
    for ln in fact._lineas(venta, tasa):
        filas.append(["1", Paragraph(_x(ln.codigo), izquierda), Paragraph(_x(ln.descripcion), izquierda),
                      soles(ln.valor), soles(ln.total), soles(ln.total)])
    items = Table(filas, colWidths=[11 * mm, 33 * mm, 64 * mm, 22 * mm, 22 * mm, 22 * mm], repeatRows=1)
    items.setStyle(TableStyle([
        ("FONTSIZE", (0, 0), (-1, -1), 8), ("BACKGROUND", (0, 0), (-1, 0), VERDE),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white), ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("GRID", (0, 0), (-1, -1), 0.3, colors.grey), ("ALIGN", (3, 0), (-1, -1), "RIGHT"),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
    ]))

    totales = Table([
        ["Op. gravada", soles(comp.gravada)], ["Op. exonerada", soles(comp.exonerada)],
        [f"IGV ({tasa:.0f} %)", soles(comp.igv)], ["IMPORTE TOTAL", soles(comp.total)],
    ], colWidths=[34 * mm, 28 * mm])
    totales.setStyle(TableStyle([
        ("FONTSIZE", (0, 0), (-1, -1), 8.5), ("ALIGN", (1, 0), (1, -1), "RIGHT"),
        ("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold"), ("LINEABOVE", (0, -1), (-1, -1), 0.8, VERDE),
    ]))
    pie = Table([[
        _qr(comp.cadena_qr, 30 * mm) if comp.cadena_qr else "",
        Paragraph("<br/>".join(v for v in [
            f"<b>SON: {importe_en_letras(comp.total)}</b>",
            _x(igv_svc.leyenda(db, comp.sucursal_id)) if exonerada else None,
            f"Resumen (hash): {_x(comp.codigo_hash)}" if comp.codigo_hash else None,
            f"Estado en SUNAT: {comp.estado.lower()}" + (
                f" - {_x(comp.motivo_anulacion)}" if comp.estado == "ANULADO" and comp.motivo_anulacion
                else f" - {_x(comp.descripcion_sunat)}" if comp.descripcion_sunat else ""),
            f"Representación impresa de la {fact.NOMBRE_TIPO[comp.tipo].lower()}. "
            "Puede consultar su validez en www.sunat.gob.pe",
        ] if v), izquierda),
        totales,
    ]], colWidths=[34 * mm, 78 * mm, 62 * mm])
    pie.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP")]))

    historia = [cabecera, Spacer(1, 5 * mm), cliente, Spacer(1, 4 * mm), items, Spacer(1, 4 * mm), pie]
    if comp.estado == "ANULADO":
        historia.insert(1, Paragraph("*** COMPROBANTE ANULADO ***", est["titulo"]))
    doc.build(historia)
    return buffer.getvalue()
