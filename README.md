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

1. Una cuenta registrada envía **Solicitar organización** con una descripción opcional. El titular y las cuentas con permiso de aprobación pueden consultar los datos del solicitante desde **Ver solicitud**. Un superusuario o una cuenta con el permiso **Puede aprobar solicitudes de organización** usa **Aprobar solicitud** en **Organizaciones** para habilitar el Checkout y enviar el enlace al solicitante. En Django Admin, un usuario del personal con ese permiso también puede aprobar desde la ficha o con **Aprobar organizaciones seleccionadas** en la lista.
2. El solicitante abre **Ver solicitud**, elige **Aceptar y pagar en Stripe** y completa el pago de prueba. El webhook asigna el rol **Encargado** y registra el fin del mes pagado. Cada factura de renovación pagada amplía la vigencia. Las organizaciones ya aprobadas antes de este cambio conservan su acceso.
3. En **Administrar**, el líder puede aprobar solicitudes, enviar invitaciones y cambiar el rol de otros miembros a **Usuario**, **Personal de la oficina** o **Encargado**. También puede cargar un icono en **Editar organización**. Obfinder convierte los archivos PNG, JPEG y WebP a WebP de hasta 256 píxeles y conserva la transparencia. El titular conserva su rol. La invitación exige verificar la dirección que recibió el correo.
4. El líder y los superusuarios aprueban reclamos y consultan el panel. Tras la aprobación, el reclamante selecciona y paga envío o recolección. Configura el **Punto de recolección** al editar la organización. Otro miembro del personal verifica el ID de Stripe del comprobante antes de registrar la entrega.

Un miembro puede tener un rol diferente en cada organización. Las solicitudes de ingreso y las invitaciones tienen su propio historial. Las fotos del catálogo y los adjuntos se sirven mediante rutas autenticadas. Las pruebas del 404 entre espacios y del 403 dentro del mismo espacio se ejecutan con `manage.py test`.

## Stripe de prueba

- Configura `STRIPE_SECRET_KEY` con una clave de prueba de Stripe.
- Crea un precio recurrente de un mes en el mismo entorno de prueba que la clave secreta y configura el ID real del **precio** (`price_…`) en `STRIPE_PRECIO_MENSUAL_ID`. Copia ese ID desde el precio del producto en Stripe. Define `RECOLECCION_MXN` si quieres cambiar los $50 MXN de prueba de la recolección. El plan, el envío y la recolección usan Stripe Checkout con tarjeta de prueba.
- Registra `/webhooks/stripe/` y usa su secreto `whsec_…` en `STRIPE_WEBHOOK_SECRET`. Suscribe `checkout.session.completed`, `checkout.session.async_payment_succeeded`, `checkout.session.async_payment_failed`, `checkout.session.expired`, `invoice.paid`, `customer.subscription.updated` y `customer.subscription.deleted`.
- En Checkout usa `4242 4242 4242 4242`, una fecha futura y un CVC de tres dígitos. Para demostrar un rechazo, usa `4000 0000 0000 0002`. Consulta las [tarjetas de prueba de Stripe](https://docs.stripe.com/testing).
- Stripe confirma los pagos mediante el webhook firmado. Al volver de Checkout, Obfinder también puede verificar en Stripe la sesión de prueba guardada en el servidor. Una confirmación activa el primer mes de la organización o registra el pago de la entrega, según lo elegido en Checkout. Las renovaciones se procesan con `invoice.paid`.
- Con el pago confirmado, el reclamante puede descargar el PDF desde el detalle y lo recibe por correo. El recibo muestra el punto de recolección o la dirección de envío, el folio del reclamo y el ID del pago. Para entrega, el personal introduce el ID tal como aparece en el PDF. El servidor lo compara con el pago confirmado del reclamo.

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

Actualiza primero la carpeta de código en OCI. Si es un clon de Git, confirma que está en `main` y ejecuta `git pull --ff-only origin main`. Si usas SFTP, sube esa versión a la carpeta que contiene `compose.prod.yaml` y conserva el `.env` de OCI. Docker construye a partir de esa carpeta local del servidor. Antes de construir, `grep -n 'id="navegacion"' plantillas/_base.html` debe encontrar el menú lateral.

El proxy de HTTPS debe enviar `Host` y `X-Forwarded-Proto` y usar el puerto de `web` (8020 de forma predeterminada). Configura `client_max_body_size 12M;` en el bloque de Obfinder si usas Nginx, para permitir que un reclamo incluya dos archivos de 5 MB. Las rutas antiguas de `/media/` deben pasar por el servicio `media` de Compose o devolver 404. Si tu proxy monta el volumen directamente, retira ese acceso antes de permitir la subida de adjuntos.

```bash
docker compose -f compose.prod.yaml build web
docker compose -f compose.prod.yaml run --rm web python manage.py migrate
docker compose -f compose.prod.yaml up -d web media
docker compose -f compose.prod.yaml exec -T web grep -n 'id="navegacion"' /code/plantillas/_base.html
docker compose -f compose.prod.yaml exec web python manage.py check --deploy
```

Si el contenedor contiene el menú nuevo pero el HTTPS público aún muestra la barra superior, revisa que el proxy de Obfinder apunta al puerto publicado por ese servicio `web`. Si Stripe rechaza la apertura de Checkout, repite el intento y consulta `docker compose -f compose.prod.yaml logs --since 10m --tail 150 web`. Busca `Checkout de entrega rechazado por Stripe` para ver el código y el ID de solicitud de Stripe.

En OCI configura `DEBUG=False`, `ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS`, cookies seguras, HTTPS, HSTS, SMTP y `ADMINS` en `.env`. Usa [el sitio publicado](https://obfinder.22130593.fs2.jcarlos19.com/) para demostrar el candado HTTPS, un 404 entre organizaciones, un 403 con rol insuficiente, un reclamo con evidencia y la confirmación del pago por webhook.
