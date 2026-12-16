# Obfinder

Obfinder ayuda a campus, centros comerciales y terminales a devolver objetos encontrados. Cada organización administra su catálogo, recibe reclamos y coordina la entrega con su propio equipo.

## Arranque local con PowerShell

Si la carpeta ya tiene `.env`, conserva sus valores. En una instalación nueva, copia `.env.ejemplo` y genera una clave para `SECRET_KEY` con `python -c "import secrets; print(secrets.token_urlsafe(50))"`.

```powershell
docker compose up -d --build
docker compose exec web python manage.py migrate
docker compose exec web python manage.py check
docker compose exec web python manage.py test
```

Para crear la primera cuenta administradora, usa `docker compose exec web python manage.py createsuperuser`. Abre [Obfinder local](http://localhost:8000/). Si usas el correo de consola, los mensajes se ven con `docker compose logs web`.

## Organizaciones y permisos

1. En Django Admin, crea el grupo **Líderes de organización**, agrega el permiso **Puede crear organizaciones como líder** y asigna el grupo a la cuenta autorizada.
2. La cuenta crea una organización desde **Organizaciones**. Obfinder le asigna el rol **Encargado** en ese espacio. La plataforma publica el espacio mediante la acción **Aprobar organizaciones seleccionadas**.
3. Una persona puede solicitar ingreso desde **Organizaciones**. El líder acepta o rechaza la solicitud desde **Miembros y plan**. Al aceptar, el catálogo aparece en **Objetos**. La invitación por correo requiere iniciar sesión con la dirección verificada que recibió el enlace.
4. El líder y los superusuarios aprueban reclamos y consultan el panel. El personal registra objetos y puede confirmar una entrega si no aprobó el reclamo. El acceso a objetos y archivos comprueba la membresía en la organización del recurso.

Un miembro puede tener un rol diferente en cada organización. Las solicitudes de ingreso y las invitaciones tienen su propio historial. Las fotos del catálogo y los adjuntos se sirven mediante rutas autenticadas. Las pruebas del 404 entre espacios y del 403 dentro del mismo espacio se ejecutan con `manage.py test`.

## Stripe de prueba

- Configura `STRIPE_SECRET_KEY` con una clave de prueba de Stripe.
- Crea un precio recurrente de un mes en el entorno de prueba y configura su ID `price_…` en `STRIPE_PRECIO_MENSUAL_ID`. El líder abre ese Checkout desde **Miembros y plan**. El plan mensual queda vinculado a la organización.
- Para una entrega a domicilio, el reclamante escribe su dirección y abre Stripe Checkout. El servidor calcula el monto. El Checkout de envío admite tarjeta y OXXO según la disponibilidad en la cuenta de Stripe. El plan mensual usa tarjeta.
- Registra el endpoint `/webhooks/stripe/` de tu entorno en Stripe y usa su secreto `whsec_…` en `STRIPE_WEBHOOK_SECRET`. Suscribe `checkout.session.completed`, `checkout.session.async_payment_succeeded`, `checkout.session.async_payment_failed`, `checkout.session.expired`, `customer.subscription.updated` y `customer.subscription.deleted`.
- Usa una [tarjeta de prueba de Stripe](https://docs.stripe.com/testing). Checkout muestra los rechazos. Un cupón OXXO deja el envío pendiente hasta que Stripe confirme el pago mediante el webhook firmado.

## Modelo de datos

```mermaid
erDiagram
    Usuario ||--o{ Membresia : participa
    Organizacion ||--o{ Membresia : delimita
    Organizacion ||--o{ InvitacionOrganizacion : envia
    Organizacion ||--o{ SolicitudSuscripcion : recibe
    Usuario ||--o{ SolicitudSuscripcion : solicita
    Organizacion ||--o{ ObjetoEncontrado : custodia
    ObjetoEncontrado }o--o{ EtiquetaObjeto : clasifica
    ObjetoEncontrado ||--o{ PreguntaVerificacion : verifica
    ObjetoEncontrado ||--o{ Reclamo : recibe
    Usuario ||--o{ Reclamo : presenta
    ObjetoEncontrado ||--o{ HistorialEstadoObjeto : audita
    Reclamo ||--o| EntregaObjeto : culmina
    Reclamo ||--o| SolicitudEnvioPago : financia
```

La membresía es única por usuario y organización para que los permisos se decidan para cada espacio. El historial conserva los cambios del objeto y la base de datos restringe a un reclamo aprobado por objeto. Cada reclamo puede tener un pago de envío. El importe y la sesión se registran en Obfinder, y los identificadores de eventos de Stripe impiden procesar dos veces el mismo webhook.

## Actualizar OCI

Sincroniza el código de la versión que probaste con GitHub y aplica estos comandos en la carpeta del despliegue. El proxy de HTTPS debe enviar `Host` y `X-Forwarded-Proto` y usar el puerto de `web` (8020 de forma predeterminada). Configura `client_max_body_size 12M;` en el bloque de Obfinder si usas Nginx, para permitir que un reclamo incluya dos archivos de 5 MB. Las rutas antiguas de `/media/` deben pasar por el servicio `media` de Compose o devolver 404. Si tu proxy monta el volumen directamente, retira ese acceso antes de permitir la subida de adjuntos.

```bash
docker compose -f compose.prod.yaml build web
docker compose -f compose.prod.yaml run --rm web python manage.py migrate
docker compose -f compose.prod.yaml up -d web media
docker compose -f compose.prod.yaml exec web python manage.py check --deploy
```

En OCI configura `DEBUG=False`, `ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS`, cookies seguras, HTTPS, HSTS, SMTP y `ADMINS` en `.env`. Usa [el sitio publicado](https://obfinder.22130593.fs2.jcarlos19.com/) para demostrar el candado HTTPS, un 404 entre organizaciones, un 403 con rol insuficiente, un reclamo con evidencia y la confirmación del pago por webhook.
