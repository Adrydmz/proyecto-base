from io import BytesIO
from xml.sax.saxutils import escape

from django.core.mail import EmailMultiAlternatives
from django.db import transaction
from django.utils import timezone

from .models import SolicitudEnvioPago


def generar_comprobante(pago):
    from reportlab.lib import colors
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer

    reclamo = pago.reclamo
    objeto = reclamo.objeto
    recoleccion = pago.modalidad == SolicitudEnvioPago.Modalidad.RECOLECCION
    titulo = "Comprobante de recolección" if recoleccion else "Comprobante de envío"
    archivo = BytesIO()
    doc = SimpleDocTemplate(
        archivo, title=titulo, author="Obfinder", topMargin=65,
        leftMargin=62, rightMargin=62, bottomMargin=60,
    )
    texto = ParagraphStyle(
        "Texto", fontName="Helvetica", fontSize=12, leading=17,
        textColor=colors.HexColor("#20242b"), splitLongWords=True,
    )
    rotulo = ParagraphStyle(
        "Rótulo", parent=texto, fontName="Helvetica-Bold",
        fontSize=10, leading=14, textColor=colors.HexColor("#8b3416"),
    )
    encabezado = ParagraphStyle(
        "Título", parent=texto, fontName="Helvetica-Bold", fontSize=27, leading=32,
    )
    filas = [
        ("Objeto", objeto.titulo),
        ("Organización", objeto.organizacion.nombre),
        ("Reclamante", reclamo.solicitante.get_full_name() or reclamo.solicitante.email),
        ("Recoger en" if recoleccion else "Enviar a", pago.direccion_envio),
        ("Pago de prueba confirmado", f"${pago.monto_mxn:,.2f} MXN · {timezone.localtime(pago.pagado_en):%d/%m/%Y %H:%M %Z}"),
        ("ID de pago de Stripe", pago.stripe_payment_intent_id),
        ("Folio de reclamo", str(reclamo.uuid)),
    ]
    contenido = [
        Paragraph("OBFINDER", rotulo),
        Spacer(1, 10),
        Paragraph(titulo, encabezado),
        Spacer(1, 24),
    ]
    for etiqueta, valor in filas:
        contenido.extend([
            Paragraph(etiqueta, rotulo),
            Paragraph(escape(valor), texto),
            Spacer(1, 14),
        ])
    indicacion = (
        "Presenta este PDF en el punto de recolección. El personal verificará el ID de pago en Obfinder."
        if recoleccion else "Conserva este comprobante como referencia del envío."
    )
    contenido.append(Paragraph(indicacion, texto))
    doc.build(contenido)
    return archivo.getvalue()


@transaction.atomic
def enviar_comprobante_confirmado(session_id):
    pago = SolicitudEnvioPago.objects.select_for_update(of=("self",)).select_related(
        "reclamo__solicitante", "reclamo__objeto__organizacion"
    ).filter(
        stripe_session_id=session_id, estado=SolicitudEnvioPago.EstadoPago.PAGADO,
        comprobante_enviado_en__isnull=True,
    ).first()
    if not pago or not pago.reclamo.solicitante.email or not pago.stripe_payment_intent_id:
        return
    correo = EmailMultiAlternatives(
        subject="Comprobante de pago de Obfinder",
        body="Tu pago de prueba se confirmó. Consulta el lugar de entrega y el ID de Stripe en el PDF adjunto.",
        to=[pago.reclamo.solicitante.email],
    )
    correo.attach_alternative(
        "<p>Tu pago de prueba se confirmó. Consulta el lugar de entrega y el ID de Stripe en el PDF adjunto.</p>",
        "text/html",
    )
    correo.attach(f"obfinder-{pago.reclamo.uuid}.pdf", generar_comprobante(pago), "application/pdf")
    if correo.send() == 1:
        pago.comprobante_enviado_en = timezone.now()
        pago.save(update_fields=["comprobante_enviado_en"])
