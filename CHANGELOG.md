# Changelog

All notable changes to BAZPOS are documented in this file. The format is based on [Keep a Changelog](https://keepachangelog.com/), and this project adheres to [Semantic Versioning](https://semver.org/).

Entries are shown to users in the app via the "Ver novedades" modal on each new release.

## [2.12.0] - 2026-12-24

### Agregado

- Ahora el carrito muestra alertas sobre tus cotizaciones por diferencias de precio o stock.

### Cambiado

- La búsqueda de códigos es más flexible y los elementos eliminados quedan archivados para consultarlos.

### Corregido

- Al reimprimir documentos se respeta la zona horaria configurada y ahora aparecen todos los husos horarios disponibles.

## [2.11.1] - 2026-12-11

### Corregido

- Corregido horario en reimpresiones de ventas y cotizaciones

## [2.11.0] - 2026-11-19

### Cambiado

- Mejoramos la experiencia en dispositivos móviles en toda la app, manteniendo intacto el diseño de escritorio.

## [2.10.0] - 2026-11-18

### Agregado

- Ahora puedes registrar pagos mixtos y abonos en los pedidos, y conciliarlos al momento de retirar.

## [2.9.0] - 2026-11-12

### Agregado

- Agrega un RUT opcional y búsqueda en las cotizaciones.
- Incorpora una ventana «Acerca de BAZPOS».

### Corregido

- Los tickets de soporte ahora se confirman como enviados solo después de validar la confirmación.

## [2.8.1] - 2026-11-11

### Corregido

- Los pedidos anulados ya no se consideran en el cierre de caja.
- El descuento Stellantis se conserva al guardar pedidos y cotizaciones.
- La configuración de lectura OCR se mantiene sincronizada para un funcionamiento consistente.

## [2.8.0] - 2026-11-09

### Cambiado

- Actualizamos el logo de BAZPOS y el ícono del carrito.

### Corregido

- Los borradores de factura ahora se conservan al usar la cámara del celular.

## [2.7.0] - 2026-11-06

### Agregado

- Carga facturas usando OCR y guarda borradores asociados a tu usuario.
- Filtra el historial de ventas y pedidos por vendedor.

## [2.6.0] - 2026-11-04

### Agregado

- Busca facturas y filtra los resultados por fecha.

### Rendimiento

- El panel principal carga más rápido y las alertas de stock se muestran por páginas.

## [2.5.0] - 2026-11-03

### Agregado

- El equipo de liderazgo ahora puede definir límites de descuento por usuario.
- La consola de administración permite corregir datos directamente.

## [2.4.0] - 2026-10-30

### Agregado

- Nuevo módulo de tickets de soporte y sugerencias.
- Ahora puedes ver los motivos y productos devueltos en cada venta.

### Corregido

- El histórico de precios muestra correctamente la carga y los errores.
- El descuento de una cotización se mantiene al convertirla en venta.

## [2.3.0] - 2026-09-10

### Agregado

- Ahora puedes modificar la cantidad de productos al hacer pedidos.
- Los comprobantes de ventas y cotizaciones incluyen el precio unitario de cada producto.

### Cambiado

- El POS y el dashboard estrenan una interfaz más clara, con búsqueda, carrito, pagos mixtos y acciones rápidas mejor organizadas.

### Corregido

- Se corrigió el ingreso manual de decimales en el margen de utilidad y se aplica el margen predeterminado configurado por la tienda.

## [2.2.2] - 2026-09-07

### Corregido

- Mejorado el contraste de botones, contornos y etiquetas para cumplir accesibilidad en todos los temas.
- El botón Anular ya no aparece para ventas de días anteriores y se bloquean esas anulaciones.

## [2.2.1] - 2026-09-07

### Corregido

- El detalle del cierre de caja ya muestra correctamente los pagos y documentos, incluso cuando el total es $0.

## [2.2.0] - 2026-09-07

### Agregado

- Nueva configuración de tienda para moneda, impuestos, redondeo, despacho, margen, medios de pago y documentos, con permisos según el rol.

### Corregido

- Se bloquean las anulaciones fuera del día y las anulaciones informativas se reflejan correctamente en el dashboard y el cierre de caja.
- El margen predeterminado de nuevos productos ahora usa la configuración de la tienda.

## [2.1.0] - 2026-09-05

### Cambiado

- Vuelve la interfaz clásica (diseño previo al rediseño) manteniendo el motor del backend actual: configuración de tienda unificada, ventas resilientes ante cortes de conexión, deducción de stock por ubicaciones y las correcciones de inventario.
- Se restaura el flujo y la apariencia anteriores en venta, caja, pedidos, proveedores, facturas, reportes y configuración.

### Corregido

- Restaurado el cálculo de IVA en el formulario de facturas (`/facturas/impuesto/`).

## [2.0.0] - 2026-09-04

### Agregado

- Nuevo diseño para el Shell, POS y Dashboard, con navegación por roles, tema claro/oscuro y esquemas de color personalizables.
- Ventas más resistentes a cortes de conexión: carrito persistente, reintentos automáticos y aviso para verificar la venta cuando se pierde la respuesta.
- Seis esquemas de color, con variantes clara y oscura, y selector de tema en Configuración que se aplica al instante.
- Configuración disponible para todos los roles; los datos de la tienda quedan restringidos a Gerente y Encargado.

### Cambiado

- El POS ahora muestra resultados sobre el carrito, permite elegir vista de lista o tabla y entrega más información del producto, como marca y código OEM.
- Encargados y gerentes pueden ajustar stock, precio y costo directamente desde la tabla de resultados.
- Configuración más flexible para moneda, idioma, formatos, medios de pago, documentos, despacho y márgenes; los valores se reflejan en toda la aplicación.
- La deducción de stock ahora permite combinar existencias de distintas ubicaciones y valida que no se descuente más de lo disponible.
- La búsqueda, los pedidos y los productos se adaptan al tipo de negocio configurado, mostrando solo los campos y opciones relevantes.

### Corregido

- Corregido el descuento de stock sin ubicación, evitando duplicados y conservando correctamente las cantidades al eliminar una ubicación.
- Mejorada la deducción de stock por ubicación, incluyendo repartos mixtos y validaciones para impedir descuentos superiores al stock disponible.
- Corregidos detalles visuales de modales, mensajes, foco de teclado, casillas de selección, tablas y estados vacíos.

### Eliminado

- Se eliminó la opción de cancelar la deducción de stock desde el modal de ubicaciones.

## [1.26.0] - 2026-09-02

### Agregado

- Catálogo público consultable con búsqueda, filtros por marca y OEM, disponibilidad por ubicación y desglose de stock.
- Ahora puedes editar los productos del catálogo directamente desde la tabla de ítems de una factura.

### Corregido

- El aviso de stock insuficiente aparece dentro de la ventana de selección de ubicación e indica el producto correspondiente.

### Rendimiento

- La aplicación carga más rápido gracias a mejoras en la carga y almacenamiento de sus recursos.

## [1.25.0] - 2026-08-28

### Agregado

- Paginación en la tabla de stock crítico y filtro «Solo con stock» en el reporte de productos.
- Se agregaron iconos y se pulieron las tarjetas y el estilo

### Corregido

- La tabla de stock crítico dejó de parpadear, recargarse y reordenarse innecesariamente.

## [1.24.0] - 2026-08-27

### Agregado

- Ahora puedes imprimir el resumen del cierre de caja, con encabezado de tienda y fecha.
- En el módulo de Cierre de caja, consulta el detalle de ventas por medio de pago, documento y devoluciones haciendo clic en sus tarjetas o filas.
- Los pedidos admiten efectivo, tarjeta, transferencia, cheque y el documento «Otros».

### Cambiado

- El cierre de caja luce más ordenado, con tarjetas del mismo tamaño en una sola fila y tablas más limpias.

### Corregido

- Puedes retirar pedidos aunque el stock quede negativo; además, se corrigen automáticamente productos mal vinculados y se pueden reconciliar pedidos al ingresar una factura.

## [1.23.0] - 2026-08-27

### Agregado

- Nuevo constructor de reportes personalizados de productos y ventas, con columnas y filtros seleccionables, paginación y exportación a CSV.
- El reporte de productos permite consultar el stock total y por ubicación a una fecha determinada.

### Corregido

- La búsqueda de productos en ventas y facturas vuelve a mostrar la última fecha de llegada.

### Rendimiento

- Mejorado el rendimiento y la estabilidad general.

## [1.22.1] - 2026-08-24

### Agregado

- Agrega un botón para ocultar o mostrar la barra lateral en escritorio.
- Recuerda la última ubicación de venta al hacer devoluciones o anulaciones.

### Corregido

- El historial de precios vuelve a cargar correctamente al abrir el detalle de un producto.

## [1.22.0] - 2026-08-23

### Rendimiento

- El historial de ventas carga más rápido al mostrar información de pedidos asociados.

## [1.21.0] - 2026-08-19

### Agregado

- Seguimiento de cotizaciones convertidas en ventas o pedidos.
- Devoluciones parciales múltiples en ventas y pedidos, incluyendo reintegro de dinero para pedidos.
- Guardado de borradores de factura y resaltado de filas con stock sin conciliar.

### Corregido

- Ahora hace check del código de producto antes de rellenar todo el formulario
- Ahora es obligatorio seleccionar documento y medio de pago antes de confirmar una venta; también se corrigió el control de cantidades al repetir aumentos o disminuciones.

## [1.20.1] - 2026-08-18

### Agregado

- El historial de ventas ahora muestra el tipo de documento y el desglose de medios de pago.

### Corregido

- Los modales del historial de pedidos aparecen centrados correctamente y el menú lateral dejó de parpadear al pasar el cursor.
- El control de cantidades ya no se queda atascado al repetir aumentos o disminuciones.

### Rendimiento

- Mejoró la velocidad de carga del detalle de ventas, especialmente en ventas asociadas a pedidos.

## [1.20.0] - 2026-08-17

### Agregado

- Chat interno entre usuarios activos para coordinarse directamente desde BAZPOS.
- Nuevo cierre de caja con medios de pago, documentos, pagos mixtos, desglose diario e historial.

### Corregido

- El stock en “Sin ubicación” ya no provoca errores al elegir ubicaciones para deducir stock y sigue descontándose automáticamente.

## [1.19.1] - 2026-08-14

### Cambiado

- El aviso de novedades se marca como visto al abrirlo.

### Corregido

- Reportes ahora se muestran correctamente aunque no haya datos disponibles.

## [1.19.0] - 2026-08-14

### Agregado

- Nuevo módulo de Reportes con gráficos de ventas, productos más vendidos, stock crítico y reportes por vendedor.

## [1.18.0] - 2026-08-13

### Agregado

- Store name configurable en runtime via STORE_NAME/.env
- Backups offsite con restic + Backblaze B2 para el VPS

## [1.17.5] - 2026-08-12

### Corregido

- Arreglos de estilo varios

## [1.17.4] - 2026-08-12

### Agregado

- Se agregó una ventana que muestra las novedades de la versión al actualizar la app.
