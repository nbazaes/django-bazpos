from django.db import IntegrityError, models, transaction
from django.db.models import Sum, Value, F
from django.db.models.functions import Coalesce
from decimal import Decimal
from django.contrib.auth.models import User
from django.utils import timezone
from gerenteApp.models import Proveedor


class Ubicacion(models.Model):
    nombre = models.CharField(max_length=100, unique=True)
    marca = models.CharField(max_length=100, blank=True, default="")
    descripcion = models.TextField(blank=True, default="")

    class Meta:
        db_table = "ubicaciones"

    def __str__(self):
        return self.nombre


def fecha_hoy():
    return timezone.now().date()


class StockProductoUbicacion(models.Model):
    producto = models.ForeignKey("Producto", on_delete=models.CASCADE, related_name="stocks_ubicacion")
    ubicacion = models.ForeignKey(Ubicacion, on_delete=models.SET_NULL, null=True, blank=True)
    cantidad = models.IntegerField(default=0)
    ubicacion_key = models.GeneratedField(
        expression=Coalesce(F("ubicacion_id"), Value(0)),
        output_field=models.IntegerField(),
        db_persist=True,
        editable=False,
    )

    class Meta:
        db_table = "stock_producto_ubicacion"
        unique_together = ("producto", "ubicacion_key")

    def __str__(self):
        ubicacion_nombre = self.ubicacion.nombre if self.ubicacion else "Sin ubicación"
        return f"{self.producto.nombre} en {ubicacion_nombre}: {self.cantidad}"


class ProductoQuerySet(models.QuerySet):
    def with_stock_actual(self):
        return self.annotate(
            stock_actual=Coalesce(Sum("stocks_ubicacion__cantidad"), Value(0))
        )


class ProductoAllManager(models.Manager):
    pass


class ProductoManager(models.Manager):
    def get_queryset(self):
        return ProductoQuerySet(self.model, using=self._db).with_stock_actual().filter(eliminado=False)


class Producto(models.Model):
    producto_id = models.AutoField(primary_key=True, verbose_name='producto_id')
    nombre = models.CharField(max_length=100, db_index=True)
    codigo_producto = models.CharField(max_length=50, unique=True)
    oem = models.CharField(max_length=50, db_index=True)
    oem_alternativo = models.TextField(null=True, blank=True, verbose_name="OEM alternativos")
    codigo_proveedor = models.CharField(max_length=50, blank=True, default="", verbose_name="Código proveedor", db_index=True)
    marca = models.CharField(max_length=100, blank=True, default='', db_index=True)
    descripcion = models.TextField()
    precio = models.IntegerField(blank=True, null=True)
    precio_costo = models.IntegerField()
    stock_minimo = models.IntegerField()
    stock_maximo = models.IntegerField()
    margen_utilidad = models.DecimalField(max_digits=5, decimal_places=2)
    proveedor = models.ForeignKey(Proveedor, on_delete=models.CASCADE)
    ignorar_stock_permanente = models.BooleanField(default=False)
    recordar_stock_desde = models.DateTimeField(null=True, blank=True)
    eliminado = models.BooleanField(default=False, db_index=True)

    all_objects = ProductoAllManager()
    objects = ProductoManager()

    class Meta:
        db_table = 'productos'
        base_manager_name = 'all_objects'
        default_manager_name = 'objects'
        indexes = [
            models.Index(fields=['marca', 'nombre']),
        ]

    def __str__(self):
        return f'{self.nombre}'

    @property
    def stock_actual(self):
        if 'stock_actual' in self.__dict__:
            return self.__dict__['stock_actual']
        if not self.pk:
            return 0
        return self.stocks_ubicacion.aggregate(
            total=Coalesce(Sum('cantidad'), Value(0))
        )['total']

    @stock_actual.setter
    def stock_actual(self, value):
        self.__dict__['stock_actual'] = value

    def save(self, *args, **kwargs):
        if self.precio_costo and self.margen_utilidad:
            from gerenteApp.pricing import round_price, tax_multiplier
            margen_total = Decimal(self.precio_costo) * (Decimal(1) + Decimal(self.margen_utilidad) / Decimal(100))
            precio_calculado = int(margen_total * tax_multiplier())
            self.precio = round_price(precio_calculado)
        super(Producto, self).save(*args, **kwargs)

class Venta(models.Model):
    usuario = models.ForeignKey(User, on_delete=models.CASCADE)
    fecha_venta = models.DateTimeField(default=timezone.now, db_index=True)
    monto_total = models.IntegerField()
    monto_subtotal = models.IntegerField(default=0)
    descuento_porcentaje = models.IntegerField(default=0)

    class MetodoPago(models.TextChoices):
        EFECTIVO = "EF", "Efectivo"
        TARJETA = "TJ", "Tarjeta"
        TRANSFERENCIA = "TR", "Transferencia"
        CHEQUE = "CH", "Cheque"

    class Documento(models.TextChoices):
        BOLETA = "BO", "Boleta"
        FACTURA = "FA", "Factura"
        OTROS = "OT", "Otros"

    class TipoDocumento(models.TextChoices):
        VENTA = 'VE', 'Venta'
        COTIZACION = 'CO', 'Cotizacion'
        PEDIDO = 'PE', 'Pedido'

    class Estado(models.TextChoices):
        PENDIENTE = 'PE', 'Pendiente'
        COMPLETADA = 'CO', 'Completada'
        CANCELADA = 'CA', 'Cancelada'
    
    estado = models.CharField(
        max_length=2, 
        choices=Estado.choices, 
        default=Estado.PENDIENTE,
        db_index=True,
    )
    tipo_documento = models.CharField(
        max_length=2,
        choices=TipoDocumento.choices,
        default=TipoDocumento.VENTA,
        db_index=True,
    )
    venta_origen = models.ForeignKey(
        'self',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='ventas_derivadas',
        verbose_name='Venta origen',
    )
    cliente_nombre = models.CharField(max_length=200, null=True, blank=True, verbose_name="Nombre del cliente")
    cliente_rut = models.CharField(max_length=20, blank=True, default="", verbose_name="RUT del cliente")
    documento_html = models.TextField(blank=True, default="")
    documento = models.CharField(
        max_length=2,
        choices=Documento.choices,
        null=True,
        blank=True,
        db_index=True,
    )
    deduccion_original = models.JSONField(default=dict, blank=True)
    idempotencia_key = models.CharField(
        max_length=36,
        unique=True,
        null=True,
        blank=True,
        verbose_name="Clave de idempotencia",
    )

    class Meta:
        db_table = 'ventas'
        indexes = [
            models.Index(fields=['estado', 'fecha_venta']),
        ]

    def __str__(self):
        return f'{self.fecha_venta}'


class PagoVenta(models.Model):
    venta = models.ForeignKey(Venta, on_delete=models.CASCADE, related_name="pagos")
    metodo_pago = models.CharField(
        max_length=2,
        choices=Venta.MetodoPago.choices,
        db_index=True,
    )
    monto = models.IntegerField()
    fecha_pago = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        db_table = "pagos_ventas"

    def __str__(self):
        return f'{self.get_metodo_pago_display()} ${self.monto}'

class DetalleVenta(models.Model):
    venta = models.ForeignKey(Venta, on_delete=models.CASCADE)
    producto = models.ForeignKey(Producto, on_delete=models.CASCADE)
    ubicacion = models.ForeignKey(Ubicacion, on_delete=models.SET_NULL, null=True, blank=True, related_name="detalle_ventas")
    cantidad = models.IntegerField()
    precio_unitario = models.IntegerField()
    precio_descontado = models.IntegerField(default=0)
    subtotal = models.IntegerField()

    class Meta:
        db_table = 'detalle_ventas'

    def __str__(self):
        return f'{self.producto.nombre}'


class Anulacion(models.Model):
    venta = models.OneToOneField(Venta, on_delete=models.CASCADE, related_name='anulacion')
    usuario = models.ForeignKey(User, on_delete=models.PROTECT)
    motivo = models.TextField()
    fecha_anulacion = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'anulaciones'

    def __str__(self):
        return f'Anulación venta #{self.venta_id}'


class Devolucion(models.Model):
    venta = models.ForeignKey(Venta, on_delete=models.CASCADE, related_name='devoluciones')
    usuario = models.ForeignKey(User, on_delete=models.PROTECT)
    motivo = models.TextField()
    fecha_devolucion = models.DateTimeField(auto_now_add=True)
    monto_devuelto = models.IntegerField(default=0)

    class Meta:
        db_table = 'devoluciones'

    def __str__(self):
        return f'Devolución venta #{self.venta_id}'


class DetalleDevolucion(models.Model):
    devolucion = models.ForeignKey(Devolucion, on_delete=models.CASCADE, related_name='detalles')
    producto = models.ForeignKey(Producto, on_delete=models.PROTECT, null=True, blank=True)
    pedido_detalle = models.ForeignKey(
        "PedidoDetalle",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="devoluciones",
    )
    nombre = models.CharField(max_length=200, blank=True, default="")
    precio_unitario = models.IntegerField(default=0)
    cantidad = models.PositiveIntegerField()
    reponer_stock = models.BooleanField(default=True)

    class Meta:
        db_table = 'detalle_devoluciones'

    def __str__(self):
        return f'{self.producto.nombre if self.producto else self.nombre} x{self.cantidad}'


class AjusteStock(models.Model):
    producto = models.ForeignKey(Producto, on_delete=models.CASCADE, related_name="ajustes_stock")
    ubicacion = models.ForeignKey(Ubicacion, on_delete=models.SET_NULL, null=True, blank=True)
    usuario = models.ForeignKey(User, on_delete=models.PROTECT)
    cantidad_anterior = models.IntegerField()
    cantidad_nueva = models.IntegerField()
    motivo = models.TextField()
    fecha_ajuste = models.DateField(default=fecha_hoy, db_index=True)

    class Meta:
        db_table = "ajustes_stock"
        ordering = ["-fecha_ajuste", "-id"]

    def __str__(self):
        ubicacion_nombre = self.ubicacion.nombre if self.ubicacion else "Sin ubicación"
        return f"Ajuste {self.producto.nombre} en {ubicacion_nombre}: {self.cantidad_anterior} → {self.cantidad_nueva}"


class StockHistorico(models.Model):
    stock = models.ForeignKey(
        StockProductoUbicacion,
        on_delete=models.CASCADE,
        related_name="historial_stock",
    )
    cantidad = models.IntegerField()
    fecha = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        db_table = "stock_historico"
        ordering = ["-fecha", "-id"]
        indexes = [
            models.Index(fields=["stock", "fecha"], name="stock_hist_stock_fecha_idx"),
        ]

    def __str__(self):
        ubicacion_nombre = self.stock.ubicacion.nombre if self.stock.ubicacion else "Sin ubicación"
        return f"{self.stock.producto.nombre} en {ubicacion_nombre}: {self.cantidad} @ {self.fecha}"


class PedidoProveedorDia(models.Model):
    fecha = models.DateField(unique=True)
    usuario = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    finalizado = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "pedidos_proveedor_dia"
        ordering = ["-fecha"]

    def __str__(self):
        return f"Pedidos proveedores {self.fecha}"


class ItemPedidoProveedor(models.Model):
    dia = models.ForeignKey(PedidoProveedorDia, on_delete=models.CASCADE, related_name="items")
    producto = models.ForeignKey(Producto, on_delete=models.SET_NULL, null=True, blank=True)
    proveedor = models.ForeignKey(Proveedor, on_delete=models.CASCADE)
    nombre_custom = models.CharField(max_length=200, blank=True, default="")
    codigo_proveedor_custom = models.CharField(max_length=50, blank=True, default="")
    pedido = models.BooleanField(default=False)
    fecha_agregado = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "items_pedido_proveedor"

    def __str__(self):
        nombre = self.producto.nombre if self.producto else self.nombre_custom
        estado = "Pedido" if self.pedido else "Pendiente"
        return f"{nombre} — {estado}"


class Pedido(models.Model):
    class Estado(models.TextChoices):
        PENDIENTE_RETIRAR = "PR", "Pendiente por retirar"
        RETIRADO = "RE", "Retirado"
        DEVUELTO = "DE", "Devuelto"
        CANCELADO = "CA", "Cancelado"

    class EstadoDocumento(models.TextChoices):
        SIN_BOLETEAR = "SB", "Sin boletear"
        BOLETEADO = "BO", "Boleteado"
        FACTURADO = "FA", "Facturado"
        OTROS = "OT", "Otros"

    usuario = models.ForeignKey(User, on_delete=models.CASCADE)
    nombre_cliente = models.CharField(max_length=200)
    rut_cliente = models.CharField(max_length=20, blank=True, default="", verbose_name="RUT del cliente")
    telefono_cliente = models.CharField(max_length=50)
    monto_subtotal = models.IntegerField()
    monto_total = models.IntegerField()
    costo_envio = models.IntegerField(default=0)
    metodo_pago = models.CharField(
        max_length=2,
        choices=Venta.MetodoPago.choices,
        default=Venta.MetodoPago.EFECTIVO,
    )
    estado = models.CharField(
        max_length=2,
        choices=Estado.choices,
        default=Estado.PENDIENTE_RETIRAR,
        db_index=True,
    )
    estado_documento = models.CharField(
        max_length=2,
        choices=EstadoDocumento.choices,
        default=EstadoDocumento.SIN_BOLETEAR,
    )
    persona_retiro = models.CharField(max_length=200, blank=True, default="")
    fecha_retiro = models.DateTimeField(null=True, blank=True)
    stock_descontado = models.BooleanField(default=False)
    activo = models.BooleanField(default=True, db_index=True)
    venta = models.ForeignKey(
        Venta,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="pedido",
    )
    es_cotizacion = models.BooleanField(default=False, verbose_name="Es cotización")
    es_abono = models.BooleanField(default=False, verbose_name="Pago parcializado (abono)")
    pedido_origen = models.ForeignKey(
        "self",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="pedidos_derivados",
        verbose_name="Pedido origen (cotización)",
    )
    fecha_creacion = models.DateTimeField(auto_now_add=True, db_index=True)
    motivo_cancelacion = models.TextField(blank=True, default="")

    class Meta:
        db_table = "pedidos"
        ordering = ["-fecha_creacion", "-id"]

    def __str__(self):
        return f"Pedido #{self.id} — {self.nombre_cliente}"


class PedidoDetalle(models.Model):
    pedido = models.ForeignKey(Pedido, on_delete=models.CASCADE, related_name="detalles")
    producto = models.ForeignKey(
        Producto,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
    )
    codigo_proveedor = models.CharField(max_length=50)
    proveedor = models.ForeignKey(Proveedor, on_delete=models.CASCADE)
    oem = models.CharField(max_length=50)
    nombre = models.CharField(max_length=200)
    precio_costo = models.IntegerField()
    porcentaje_utilidad = models.DecimalField(max_digits=5, decimal_places=2)
    precio_final = models.IntegerField()
    cantidad = models.PositiveIntegerField(default=1)
    sumar_envio = models.BooleanField(default=True)
    cost_modifiers = models.JSONField(default=list, blank=True)

    class Meta:
        db_table = "pedido_detalles"

    def __str__(self):
        return f"{self.nombre} x{self.cantidad}"


class CierreCaja(models.Model):
    fecha = models.DateField(db_index=True)
    usuario = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    total_vendido = models.IntegerField(default=0)
    total_devoluciones = models.IntegerField(default=0)
    total_anulaciones = models.IntegerField(default=0)
    total_final = models.IntegerField(default=0)
    cantidad_ventas = models.IntegerField(default=0)
    efectivo = models.IntegerField(default=0)
    tarjeta = models.IntegerField(default=0)
    transferencia = models.IntegerField(default=0)
    cheque = models.IntegerField(default=0)
    pago_sin_clasificar = models.IntegerField(default=0)
    boleta = models.IntegerField(default=0)
    factura = models.IntegerField(default=0)
    otros = models.IntegerField(default=0)
    doc_sin_clasificar = models.IntegerField(default=0)
    desglose = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "cierres_caja"
        ordering = ["-created_at"]

    def __str__(self):
        return f"Cierre de caja {self.fecha}"


class ProductoEliminado(models.Model):
    producto = models.OneToOneField(
        Producto,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="registro_eliminacion",
    )
    producto_id_original = models.IntegerField(db_index=True)
    nombre = models.CharField(max_length=100, db_index=True)
    codigo_producto = models.CharField(max_length=50, db_index=True)
    oem = models.CharField(max_length=50, blank=True, default="", db_index=True)
    oem_alternativo = models.TextField(null=True, blank=True, verbose_name="OEM alternativos")
    codigo_proveedor = models.CharField(max_length=50, blank=True, default="", db_index=True)
    marca = models.CharField(max_length=100, blank=True, default="", db_index=True)
    descripcion = models.TextField(blank=True, default="")
    precio = models.IntegerField(blank=True, null=True)
    precio_costo = models.IntegerField(default=0)
    stock_minimo = models.IntegerField(default=0)
    stock_maximo = models.IntegerField(default=0)
    margen_utilidad = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal("0"))
    proveedor = models.ForeignKey(Proveedor, on_delete=models.SET_NULL, null=True, blank=True)
    proveedor_nombre = models.CharField(max_length=150, blank=True, default="")
    stock_total = models.IntegerField(default=0)
    stocks_ubicacion_snapshot = models.JSONField(default=list, blank=True)
    eliminado_por = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    fecha_eliminacion = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        db_table = "productos_eliminados"
        ordering = ["-fecha_eliminacion"]
        verbose_name = "Producto eliminado"
        verbose_name_plural = "Productos eliminados"

    def __str__(self):
        return f"{self.codigo_producto} — {self.nombre}"

    @classmethod
    def archivar(cls, producto, usuario=None):
        with transaction.atomic():
            locked = Producto.all_objects.select_for_update().select_related("proveedor").get(pk=producto.pk)
            if locked.eliminado:
                existing = cls.objects.filter(producto_id=locked.pk).first()
                if existing:
                    return existing

            stocks = list(
                locked.stocks_ubicacion.select_for_update().select_related("ubicacion").all()
            )
            snapshot = [
                {
                    "ubicacion_id": s.ubicacion_id,
                    "ubicacion_nombre": s.ubicacion.nombre if s.ubicacion else "Sin ubicación",
                    "cantidad": s.cantidad,
                }
                for s in stocks
            ]
            stock_total = sum(s.cantidad for s in stocks)
            eliminado_por = usuario if (usuario and getattr(usuario, "is_authenticated", False)) else None

            registro = cls.objects.create(
                producto=locked,
                producto_id_original=locked.pk,
                nombre=locked.nombre,
                codigo_producto=locked.codigo_producto,
                oem=locked.oem,
                oem_alternativo=locked.oem_alternativo,
                codigo_proveedor=locked.codigo_proveedor,
                marca=locked.marca,
                descripcion=locked.descripcion,
                precio=locked.precio,
                precio_costo=locked.precio_costo,
                stock_minimo=locked.stock_minimo,
                stock_maximo=locked.stock_maximo,
                margen_utilidad=locked.margen_utilidad,
                proveedor=locked.proveedor,
                proveedor_nombre=locked.proveedor.nombre if locked.proveedor_id else "",
                stock_total=stock_total,
                stocks_ubicacion_snapshot=snapshot,
                eliminado_por=eliminado_por,
            )

            tombstone = f"__DEL_{locked.pk}__{locked.codigo_producto}"[:50]
            Producto.all_objects.filter(pk=locked.pk).update(
                eliminado=True,
                codigo_producto=tombstone,
            )
            return registro

    def restaurar(self):
        with transaction.atomic():
            registro = (
                ProductoEliminado.objects.select_for_update()
                .filter(pk=self.pk)
                .first()
            )
            if registro is None:
                raise ValueError("El registro de eliminación ya fue procesado.")
            if not registro.producto_id:
                raise ValueError("El producto original ya no existe en la base de datos.")
            Producto.all_objects.select_for_update().filter(pk=registro.producto_id).first()
            if (
                Producto.all_objects.filter(codigo_producto=registro.codigo_producto)
                .exclude(pk=registro.producto_id)
                .exists()
            ):
                raise ValueError(
                    f"Ya existe otro producto con el código '{registro.codigo_producto}'."
                )
            try:
                Producto.all_objects.filter(pk=registro.producto_id).update(
                    eliminado=False,
                    codigo_producto=registro.codigo_producto,
                )
            except IntegrityError as exc:
                raise ValueError(
                    f"Ya existe otro producto con el código '{registro.codigo_producto}'."
                ) from exc
            restored = Producto.objects.get(pk=registro.producto_id)
            registro.delete()
            return restored
