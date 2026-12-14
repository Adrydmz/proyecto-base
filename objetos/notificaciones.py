from django.core.mail import EmailMultiAlternatives
from django.template.loader import render_to_string


def _enviar_correo(asunto, destinatarios, plantilla_txt, plantilla_html, contexto):
    destinatarios_limpios = [c for c in destinatarios if c]
    if not destinatarios_limpios:
        return

    cuerpo_txt = render_to_string(plantilla_txt, contexto)
    cuerpo_html = render_to_string(plantilla_html, contexto)

    mensaje = EmailMultiAlternatives(
        subject=asunto,
        body=cuerpo_txt,
        to=destinatarios_limpios,
    )
    mensaje.attach_alternative(cuerpo_html, "text/html")
    mensaje.send()


def notificar_nuevo_reclamo(reclamo, correos_personal):
    _enviar_correo(
        asunto=f"Nuevo reclamo en {reclamo.objeto.organizacion.nombre}: {reclamo.objeto.titulo}",
        destinatarios=correos_personal,
        plantilla_txt="objetos/correos/nuevo_reclamo.txt",
        plantilla_html="objetos/correos/nuevo_reclamo.html",
        contexto={"reclamo": reclamo, "objeto": reclamo.objeto},
    )


def notificar_resolucion_reclamo(reclamo):
    correo_solicitante = getattr(reclamo.solicitante, "email", "")
    _enviar_correo(
        asunto=f"Actualización de reclamo: {reclamo.objeto.titulo}",
        destinatarios=[correo_solicitante],
        plantilla_txt="objetos/correos/resolucion_reclamo.txt",
        plantilla_html="objetos/correos/resolucion_reclamo.html",
        contexto={"reclamo": reclamo, "objeto": reclamo.objeto},
    )


def notificar_entrega_objeto(entrega):
    correo_solicitante = getattr(entrega.reclamo.solicitante, "email", "")
    _enviar_correo(
        asunto=f"Entrega registrada: {entrega.objeto.titulo}",
        destinatarios=[correo_solicitante],
        plantilla_txt="objetos/correos/entrega_objeto.txt",
        plantilla_html="objetos/correos/entrega_objeto.html",
        contexto={"entrega": entrega, "objeto": entrega.objeto},
    )
