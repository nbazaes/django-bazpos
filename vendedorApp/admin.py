from django.contrib import admin, messages

from bazpos.admin_site import inline, register_models
from . import models


@admin.action(description="Restaurar productos seleccionados")
def restaurar_productos(modeladmin, request, queryset):
    restored = 0
    errors = []
    for registro in queryset.select_related("producto"):
        try:
            registro.restaurar()
            restored += 1
        except ValueError as exc:
            errors.append(f"{registro.codigo_producto}: {exc}")
    if restored:
        modeladmin.message_user(
            request,
            f"Se restauraron {restored} producto(s).",
            level=messages.SUCCESS,
        )
    for err in errors:
        modeladmin.message_user(request, err, level=messages.ERROR)


register_models(models, {
    'Producto': {
        'readonly_fields': ('stock_actual',),
        'search_fields': ('=producto_id', 'nombre', 'codigo_producto', 'oem', 'oem_alternativo', 'codigo_proveedor', 'marca'),
        'list_display': ('producto_id', 'nombre', 'codigo_producto', 'marca', 'precio_costo', 'precio', 'stock_actual', 'proveedor'),
        'list_filter': ('marca', 'proveedor'),
        'inlines': [inline(models.StockProductoUbicacion, fields=('ubicacion', 'cantidad'))],
        'fieldsets': (
            ('Identificación', {'fields': ('producto_id', 'nombre', 'codigo_producto', 'marca', 'proveedor', 'oem', 'oem_alternativo', 'codigo_proveedor', 'descripcion')}),
            ('Precios', {'fields': ('precio_costo', 'margen_utilidad', 'precio'), 'description': 'El precio ingresado se conserva como corrección directa.'}),
            ('Inventario y recordatorios', {'fields': ('stock_actual', 'stock_minimo', 'stock_maximo', 'ignorar_stock_permanente', 'recordar_stock_desde')}),
        ),
    },
    'ProductoEliminado': {
        'list_display': ('producto_id_original', 'codigo_producto', 'nombre', 'marca', 'stock_total', 'eliminado_por', 'fecha_eliminacion'),
        'search_fields': ('=producto_id_original', 'codigo_producto', 'nombre', 'oem', 'oem_alternativo', 'codigo_proveedor', 'marca'),
        'list_filter': ('fecha_eliminacion', 'eliminado_por', 'marca'),
        'actions': [restaurar_productos],
    },
    'Venta': {'list_display': ('id', 'usuario', 'fecha_venta', 'monto_total', 'estado', 'tipo_documento'), 'inlines': [inline(models.DetalleVenta), inline(models.PagoVenta)], 'list_filter': ('estado', 'tipo_documento', 'fecha_venta')},
    'Devolucion': {'list_display': ('id', 'venta', 'usuario', 'fecha_devolucion', 'monto_devuelto'), 'inlines': [inline(models.DetalleDevolucion)]},
    'Pedido': {'list_display': ('id', 'nombre_cliente', 'fecha_creacion', 'estado', 'monto_total', 'activo'), 'inlines': [inline(models.PedidoDetalle)], 'list_filter': ('estado', 'activo', 'es_cotizacion')},
    'PedidoProveedorDia': {'inlines': [inline(models.ItemPedidoProveedor)]},
    'AjusteStock': {'list_display': ('id', 'producto', 'ubicacion', 'cantidad_anterior', 'cantidad_nueva', 'usuario', 'fecha_ajuste'), 'list_filter': ('fecha_ajuste', 'ubicacion')},
    'StockHistorico': {'list_display': ('id', 'stock', 'cantidad', 'fecha'), 'list_filter': ('fecha',), 'list_select_related': ('stock__producto', 'stock__ubicacion')},
    'StockProductoUbicacion': {'list_select_related': ('producto', 'ubicacion')},
    'DetalleDevolucion': {'list_select_related': ('producto', 'devolucion', 'pedido_detalle')},
    'CierreCaja': {'list_display': ('id', 'fecha', 'usuario', 'total_final', 'cantidad_ventas', 'created_at'), 'list_filter': ('fecha',)},
})
