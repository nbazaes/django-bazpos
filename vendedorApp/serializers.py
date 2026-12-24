from decimal import Decimal

from django.db import IntegrityError, transaction
from django.db.models import Sum
from rest_framework import serializers

from gerenteApp.models import PrecioHistorico, StoreConfig, PoliticaDescuentoUsuario
from vendedorApp.stock_utils import resolver_producto_por_identidad
from vendedorApp.timezone_guard import log_cruce
from vendedorApp.models import (
    AjusteStock,
    Anulacion,
    DetalleDevolucion,
    DetalleVenta,
    Devolucion,
    ItemPedidoProveedor,
    PagoVenta,
    Pedido,
    PedidoDetalle,
    PedidoProveedorDia,
    Producto,
    StockProductoUbicacion,
    Ubicacion,
    Venta,
)


class UbicacionSerializer(serializers.ModelSerializer):
    class Meta:
        model = Ubicacion
        fields = ["id", "nombre", "descripcion"]


class ProductoSerializer(serializers.ModelSerializer):
    proveedor_nombre = serializers.CharField(source="proveedor.nombre", read_only=True)
    stock_actual = serializers.IntegerField(read_only=True)
    ubicaciones_stock = serializers.SerializerMethodField()
    ultima_fecha_llegada = serializers.DateField(read_only=True, allow_null=True)

    class Meta:
        model = Producto
        fields = [
            "producto_id",
            "nombre",
            "codigo_producto",
            "oem",
            "oem_alternativo",
            "codigo_proveedor",
            "marca",
            "descripcion",
            "precio",
            "precio_costo",
            "stock_minimo",
            "stock_maximo",
            "stock_actual",
            "margen_utilidad",
            "proveedor",
            "proveedor_nombre",
            "ubicaciones_stock",
            "ultima_fecha_llegada",
        ]

    def get_ubicaciones_stock(self, obj):
        prefetched = "stocks_ubicacion" in getattr(obj, "_prefetched_objects_cache", {})
        stocks = (
            obj.stocks_ubicacion.all()
            if prefetched
            else obj.stocks_ubicacion.select_related("ubicacion").all()
        )
        return [
            {
                "ubicacion_id": s.ubicacion.id if s.ubicacion else None,
                "nombre": s.ubicacion.nombre if s.ubicacion else "Sin ubicación",
                "cantidad": s.cantidad,
            }
            for s in stocks
            if s.cantidad > 0
        ]


class CatalogoProductoSerializer(serializers.ModelSerializer):
    stock_actual = serializers.IntegerField(read_only=True)
    ubicaciones_stock = serializers.SerializerMethodField()

    class Meta:
        model = Producto
        fields = [
            "producto_id",
            "nombre",
            "marca",
            "descripcion",
            "codigo_producto",
            "oem",
            "oem_alternativo",
            "precio",
            "stock_actual",
            "ubicaciones_stock",
        ]

    def get_ubicaciones_stock(self, obj):
        prefetched = "stocks_ubicacion" in getattr(obj, "_prefetched_objects_cache", {})
        stocks = (
            obj.stocks_ubicacion.all()
            if prefetched
            else obj.stocks_ubicacion.select_related("ubicacion").all()
        )
        return [
            {
                "ubicacion_id": s.ubicacion.id if s.ubicacion else None,
                "nombre": s.ubicacion.nombre if s.ubicacion else "Sin ubicación",
                "cantidad": s.cantidad,
            }
            for s in stocks
            if s.cantidad > 0
        ]


class VentaDetalleInputSerializer(serializers.Serializer):
    producto_id = serializers.IntegerField()
    cantidad = serializers.IntegerField(min_value=1)
    precio = serializers.IntegerField(min_value=0)


class DetalleVentaSerializer(serializers.ModelSerializer):
    producto_nombre = serializers.CharField(source="producto.nombre", read_only=True)
    codigo_producto = serializers.CharField(source="producto.codigo_producto", read_only=True)
    producto_oem = serializers.CharField(source="producto.oem", read_only=True)
    producto_marca = serializers.CharField(source="producto.marca", read_only=True)
    producto_precio_actual = serializers.IntegerField(source="producto.precio", read_only=True, allow_null=True)
    producto_stock_actual = serializers.SerializerMethodField()
    producto_eliminado = serializers.BooleanField(source="producto.eliminado", read_only=True)
    ubicacion_id = serializers.IntegerField(source="ubicacion.id", read_only=True, allow_null=True)
    ubicacion_nombre = serializers.CharField(source="ubicacion.nombre", read_only=True, allow_null=True)

    class Meta:
        model = DetalleVenta
        fields = [
            "id",
            "producto",
            "codigo_producto",
            "producto_oem",
            "producto_nombre",
            "producto_marca",
            "producto_precio_actual",
            "producto_stock_actual",
            "producto_eliminado",
            "ubicacion_id",
            "ubicacion_nombre",
            "cantidad",
            "precio_unitario",
            "precio_descontado",
            "subtotal",
        ]

    def get_producto_stock_actual(self, obj):
        if not obj.producto_id:
            return None
        return obj.producto.__dict__.get("stock_actual")


class PagoVentaSerializer(serializers.ModelSerializer):
    metodo_pago_display = serializers.CharField(source="get_metodo_pago_display", read_only=True)

    class Meta:
        model = PagoVenta
        fields = ["id", "metodo_pago", "metodo_pago_display", "monto", "fecha_pago"]


class VentaSerializer(serializers.ModelSerializer):
    detalles = DetalleVentaSerializer(many=True, source="detalleventa_set", read_only=True)
    pagos = serializers.SerializerMethodField()
    usuario_nombre = serializers.CharField(source="usuario.username", read_only=True)
    tipo_documento_display = serializers.CharField(source="get_tipo_documento_display", read_only=True)
    estado_display = serializers.CharField(source="get_estado_display", read_only=True)
    documento_display = serializers.SerializerMethodField()
    productos_devueltos = serializers.SerializerMethodField()
    montos_devueltos = serializers.SerializerMethodField()
    monto_devuelto = serializers.SerializerMethodField()
    monto_descuento = serializers.SerializerMethodField()
    convertido = serializers.SerializerMethodField()
    venta_derivada_id = serializers.SerializerMethodField()
    devoluciones_detalle = serializers.SerializerMethodField()
    motivo_anulacion = serializers.SerializerMethodField()

    class Meta:
        model = Venta
        fields = [
            "id",
            "usuario",
            "usuario_nombre",
            "fecha_venta",
            "monto_total",
            "monto_subtotal",
            "descuento_porcentaje",
            "monto_descuento",
            "estado",
            "estado_display",
            "tipo_documento",
            "tipo_documento_display",
            "venta_origen",
            "convertido",
            "venta_derivada_id",
            "cliente_nombre",
            "cliente_rut",
            "documento_html",
            "documento",
            "documento_display",
            "pagos",
            "detalles",
            "productos_devueltos",
            "montos_devueltos",
            "monto_devuelto",
            "devoluciones_detalle",
            "motivo_anulacion",
        ]

    def get_pagos(self, obj):
        pagos = list(obj.pagos.all())
        if pagos:
            return PagoVentaSerializer(pagos, many=True).data
        if obj.tipo_documento == Venta.TipoDocumento.PEDIDO:
            pedido = obj.pedido.first()
            if pedido:
                if pedido.es_abono:
                    return []
                return [
                    {
                        "id": None,
                        "metodo_pago": pedido.metodo_pago,
                        "metodo_pago_display": pedido.get_metodo_pago_display(),
                        "monto": obj.monto_total,
                        "fecha_pago": obj.fecha_venta,
                    }
                ]
        return []

    def get_documento_display(self, obj):
        if obj.documento:
            return obj.get_documento_display()
        if obj.tipo_documento == Venta.TipoDocumento.PEDIDO:
            pedido = obj.pedido.first()
            if pedido:
                return pedido.get_estado_documento_display()
        return None

    def get_monto_descuento(self, obj):
        if obj.descuento_porcentaje and obj.monto_subtotal:
            return obj.monto_subtotal - obj.monto_total
        return 0

    def get_productos_devueltos(self, obj):
        resultado = {}
        for devolucion in obj.devoluciones.all():
            for dd in devolucion.detalles.all():
                if dd.producto_id is not None:
                    resultado[dd.producto_id] = resultado.get(dd.producto_id, 0) + dd.cantidad
        return resultado

    def get_devoluciones_detalle(self, obj):
        return [
            {
                "id": devolucion.id,
                "motivo": devolucion.motivo,
                "fecha_devolucion": devolucion.fecha_devolucion,
                "detalles": DetalleDevolucionSerializer(devolucion.detalles.all(), many=True).data,
            }
            for devolucion in obj.devoluciones.all()
        ]

    def get_motivo_anulacion(self, obj):
        try:
            return obj.anulacion.motivo
        except Anulacion.DoesNotExist:
            return None

    def _venta_derivada(self, obj):
        return obj.ventas_derivadas.all().first()

    def get_convertido(self, obj):
        if obj.tipo_documento != Venta.TipoDocumento.COTIZACION:
            return False
        return self._venta_derivada(obj) is not None

    def get_venta_derivada_id(self, obj):
        if obj.tipo_documento != Venta.TipoDocumento.COTIZACION:
            return None
        venta_derivada = self._venta_derivada(obj)
        return venta_derivada.id if venta_derivada else None

    def get_montos_devueltos(self, obj):
        venta_detalles = {
            dv.producto_id: dv for dv in obj.detalleventa_set.all()
        }
        resultado = {}
        for devolucion in obj.devoluciones.all():
            for dd in devolucion.detalles.all():
                pid = dd.producto_id
                if pid is None:
                    continue
                if dd.precio_unitario > 0:
                    monto = dd.precio_unitario
                else:
                    dv = venta_detalles.get(pid)
                    if dv is None:
                        monto = 0
                    else:
                        price = dv.precio_descontado if dv.precio_descontado > 0 else dv.precio_unitario
                        monto = dd.cantidad * price
                resultado[pid] = resultado.get(pid, 0) + monto
        return resultado

    def get_monto_devuelto(self, obj):
        return sum(d.monto_devuelto for d in obj.devoluciones.all())


def _round_total(amount):
    from gerenteApp.pricing import round_sale_total

    return round_sale_total(amount)


def _distribute_discount(monto_subtotal, monto_total, descuento_porcentaje, items_data):
    if descuento_porcentaje == 0:
        return [precio_unit for _, _, precio_unit, _ in items_data]

    n = len(items_data)
    shares = [sub * monto_total / monto_subtotal for _, _, _, sub in items_data]
    floored = [int(s // 1000) * 1000 for s in shares]
    remainders = [shares[i] - floored[i] for i in range(n)]

    total_floor = sum(floored)
    gap = (monto_total - total_floor) // 1000

    sorted_idx = sorted(range(n), key=lambda i: remainders[i], reverse=True)
    for k in range(gap):
        floored[sorted_idx[k % n]] += 1000

    return [floored[i] // items_data[i][0] for i in range(n)]


class PagoVentaInputSerializer(serializers.Serializer):
    metodo_pago = serializers.CharField(max_length=2)
    monto = serializers.IntegerField(min_value=1)


class RegistrarVentaSerializer(serializers.Serializer):
    productos = VentaDetalleInputSerializer(many=True)
    total = serializers.IntegerField(min_value=0)
    descuento_porcentaje = serializers.IntegerField(min_value=0, max_value=100, default=0, required=False)
    monto_subtotal = serializers.IntegerField(min_value=0, required=False)
    tipo_documento = serializers.ChoiceField(
        choices=Venta.TipoDocumento.choices,
        default=Venta.TipoDocumento.VENTA,
        required=False,
    )
    venta_origen = serializers.IntegerField(required=False, allow_null=True)
    cliente_nombre = serializers.CharField(max_length=200, required=False, allow_blank=True, default="")
    cliente_rut = serializers.CharField(max_length=20, required=False, allow_blank=True, default="")
    documento = serializers.CharField(
        max_length=2,
        default=None,
        required=False,
        allow_blank=True,
        allow_null=True,
    )
    pagos = PagoVentaInputSerializer(many=True, required=False)
    idempotencia_key = serializers.CharField(
        max_length=36,
        required=False,
        allow_null=True,
        allow_blank=True,
        default=None,
    )

    def validate_venta_origen(self, value):
        if value is None:
            return None
        try:
            origen = Venta.objects.get(id=value)
        except Venta.DoesNotExist:
            raise serializers.ValidationError("La cotización de origen no existe")
        if origen.tipo_documento != Venta.TipoDocumento.COTIZACION:
            raise serializers.ValidationError("El origen debe ser una cotización")
        if (
            origen.ventas_derivadas
            .exclude(estado=Venta.Estado.CANCELADA)
            .exists()
        ):
            raise serializers.ValidationError("Esta cotización ya fue convertida a venta")
        return value

    def validate(self, data):
        subtotal = data.get("monto_subtotal")
        total = data.get("total")
        descuento = data.get("descuento_porcentaje", 0)
        maximo = PoliticaDescuentoUsuario.maximo_efectivo(self.context["request"].user)
        if descuento > maximo:
            raise serializers.ValidationError({
                "descuento_porcentaje": f"Tu descuento máximo permitido es {maximo}%."
            })

        if descuento > 0:
            if not subtotal:
                raise serializers.ValidationError({"monto_subtotal": "Requerido cuando se aplica descuento"})

            discounted = int(subtotal * (1 - descuento / 100))
            expected = _round_total(discounted)

            if total != expected:
                raise serializers.ValidationError({
                    "total": f"El total con descuento no coincide con el redondeo esperado. "
                             f"Subtotal={subtotal}, descuento={descuento}%, esperado={expected}, recibido={total}"
                })

        pagos = data.get("pagos")
        if pagos is not None:
            suma = sum(p["monto"] for p in pagos)
            if suma != total:
                diferencia = total - suma
                signo = "faltan" if diferencia > 0 else "sobran"
                raise serializers.ValidationError({
                    "pagos": f"La suma de los pagos (${suma}) no coincide con el total (${total}). "
                             f"{signo.capitalize()} ${abs(diferencia)}."
                })

        config = StoreConfig.current()
        if pagos is not None:
            metodos_validos = {m["code"] for m in config.active_payment_methods()}
            invalidos = [p["metodo_pago"] for p in pagos if p["metodo_pago"] not in metodos_validos]
            if invalidos:
                raise serializers.ValidationError({
                    "pagos": f"Medios de pago no configurados: {', '.join(invalidos)}"
                })

        documento = data.get("documento")
        if documento is None or documento == "":
            docs = config.active_document_types()
            data["documento"] = docs[0]["code"] if docs else None
        elif documento not in {d["code"] for d in config.active_document_types()}:
            raise serializers.ValidationError({
                "documento": f"Documento no configurado: {documento}"
            })

        return data

    @transaction.atomic
    def create(self, validated_data):
        idempotencia_key = validated_data.get("idempotencia_key") or None
        if idempotencia_key:
            existente = Venta.objects.filter(idempotencia_key=idempotencia_key).first()
            if existente:
                return existente
            try:
                with transaction.atomic():
                    return self._crear_venta(validated_data, idempotencia_key)
            except IntegrityError:
                existente = Venta.objects.filter(idempotencia_key=idempotencia_key).first()
                if existente:
                    return existente
                raise
        return self._crear_venta(validated_data, idempotencia_key)

    def _crear_venta(self, validated_data, idempotencia_key=None):
        request = self.context["request"]
        productos = validated_data["productos"]
        total = validated_data["total"]
        descuento_porcentaje = validated_data.get("descuento_porcentaje", 0)
        monto_subtotal = validated_data.get("monto_subtotal", total)
        tipo_documento = validated_data.get("tipo_documento", Venta.TipoDocumento.VENTA)
        estado = Venta.Estado.COMPLETADA if tipo_documento == Venta.TipoDocumento.VENTA else Venta.Estado.PENDIENTE
        pagos_data = validated_data.get("pagos")

        items_data = []
        for item in productos:
            try:
                producto = Producto.objects.select_for_update().get(producto_id=item["producto_id"])
            except Producto.DoesNotExist:
                raise serializers.ValidationError(
                    {"productos": f"Producto {item['producto_id']} no encontrado"}
                )
            cantidad = item["cantidad"]
            subtotal = item["precio"]

            if producto.stock_actual < cantidad:
                raise serializers.ValidationError(
                    {"productos": f"Stock insuficiente para {producto.nombre}"}
                )

            items_data.append((cantidad, producto, subtotal))

        precios_descontados = _distribute_discount(
            monto_subtotal, total, descuento_porcentaje,
            [(cant, producto.precio, producto.precio, subtotal) for cant, producto, subtotal in items_data],
        )

        venta = Venta.objects.create(
            usuario=request.user,
            monto_total=total,
            monto_subtotal=monto_subtotal,
            descuento_porcentaje=descuento_porcentaje,
            estado=estado,
            tipo_documento=tipo_documento,
            venta_origen_id=validated_data.get("venta_origen"),
            cliente_nombre=validated_data.get("cliente_nombre", "") or "",
            cliente_rut=validated_data.get("cliente_rut", ""),
            documento=validated_data.get("documento"),
            idempotencia_key=idempotencia_key,
        )

        if tipo_documento == Venta.TipoDocumento.VENTA:
            if pagos_data:
                for pago in pagos_data:
                    PagoVenta.objects.create(
                        venta=venta,
                        metodo_pago=pago["metodo_pago"],
                        monto=pago["monto"],
                    )
            else:
                PagoVenta.objects.create(
                    venta=venta,
                    metodo_pago=Venta.MetodoPago.EFECTIVO,
                    monto=total,
                )

        for i, (cantidad, producto, subtotal) in enumerate(items_data):
            detalle = DetalleVenta.objects.create(
                venta=venta,
                producto=producto,
                cantidad=cantidad,
                precio_unitario=producto.precio,
                precio_descontado=precios_descontados[i],
                subtotal=subtotal,
            )

            if tipo_documento != Venta.TipoDocumento.VENTA:
                continue

            restante = cantidad
            deduccion_producto = {}
            stocks = StockProductoUbicacion.objects.select_for_update().filter(
                producto=producto, cantidad__gt=0
            ).order_by("-cantidad")
            for stock in stocks:
                if restante <= 0:
                    break
                disponible = min(stock.cantidad, restante)
                stock.cantidad -= disponible
                stock.save(update_fields=["cantidad"])
                restante -= disponible
                key = str(stock.ubicacion_id)
                deduccion_producto[key] = deduccion_producto.get(key, 0) + disponible
                if not detalle.ubicacion_id:
                    detalle.ubicacion_id = stock.ubicacion_id

            if detalle.ubicacion_id:
                detalle.save(update_fields=["ubicacion"])
            if deduccion_producto:
                venta.deduccion_original[str(producto.producto_id)] = deduccion_producto

        if venta.deduccion_original:
            venta.save(update_fields=["deduccion_original"])

        log_cruce(venta, actor=request.user)
        return venta


class AnulacionInputSerializer(serializers.Serializer):
    motivo = serializers.CharField(trim_whitespace=False)

    class RestauracionItem(serializers.Serializer):
        producto_id = serializers.IntegerField()
        ubicacion_id = serializers.IntegerField()
        cantidad = serializers.IntegerField(min_value=1)

    restauraciones = RestauracionItem(many=True)


class AnulacionSerializer(serializers.ModelSerializer):
    usuario_nombre = serializers.CharField(source="usuario.username", read_only=True)

    class Meta:
        model = Anulacion
        fields = ["id", "venta", "usuario_nombre", "motivo", "fecha_anulacion"]
        read_only_fields = ["id", "fecha_anulacion"]


class DetalleDevolucionSerializer(serializers.ModelSerializer):
    producto_nombre = serializers.SerializerMethodField()
    codigo_producto = serializers.SerializerMethodField()

    class Meta:
        model = DetalleDevolucion
        fields = ["id", "producto", "codigo_producto", "producto_nombre", "cantidad", "precio_unitario", "reponer_stock"]

    def get_producto_nombre(self, obj):
        if obj.producto:
            return obj.producto.nombre
        return obj.nombre or (obj.pedido_detalle.nombre if obj.pedido_detalle else "")

    def get_codigo_producto(self, obj):
        if obj.producto:
            return obj.producto.codigo_producto
        if obj.pedido_detalle:
            return obj.pedido_detalle.codigo_proveedor
        return ""


class DevolucionSerializer(serializers.ModelSerializer):
    detalles = DetalleDevolucionSerializer(many=True, read_only=True)
    usuario_nombre = serializers.CharField(source="usuario.username", read_only=True)
    venta_fecha = serializers.DateTimeField(source="venta.fecha_venta", read_only=True)
    venta_usuario = serializers.CharField(source="venta.usuario.username", read_only=True)
    venta_tipo = serializers.CharField(source="venta.tipo_documento", read_only=True)
    pedido_id = serializers.SerializerMethodField()
    monto_devuelto = serializers.SerializerMethodField()

    class Meta:
        model = Devolucion
        fields = ["id", "venta", "venta_fecha", "venta_usuario", "usuario_nombre", "motivo", "fecha_devolucion", "monto_devuelto", "detalles", "venta_tipo", "pedido_id"]
        read_only_fields = ["id", "fecha_devolucion"]

    def get_pedido_id(self, obj):
        pedido = obj.venta.pedido.first()
        return pedido.id if pedido else None

    def get_monto_devuelto(self, obj):
        if obj.monto_devuelto > 0:
            return obj.monto_devuelto

        venta_detalles = {dv.producto_id: dv for dv in obj.venta.detalleventa_set.all()}
        total = 0
        for detalle in obj.detalles.all():
            dv = venta_detalles.get(detalle.producto_id)
            if dv:
                price = dv.precio_descontado if dv.precio_descontado > 0 else dv.precio_unitario
                total += detalle.cantidad * price
        return total


class DevolucionInputSerializer(serializers.Serializer):
    motivo = serializers.CharField(trim_whitespace=False)

    class ProductoItem(serializers.Serializer):
        producto_id = serializers.IntegerField()
        cantidad = serializers.IntegerField(min_value=1)
        reponer_stock = serializers.BooleanField(default=True)
        ubicacion_id = serializers.IntegerField(required=False, allow_null=True)
        monto_devuelto = serializers.IntegerField(required=False, allow_null=True, min_value=0)

    productos = ProductoItem(many=True)

    def validate(self, data):
        if not data.get("productos"):
            raise serializers.ValidationError(
                {"productos": "Debe seleccionar al menos un producto a devolver"}
            )
        return data


class DevolverPedidoInputSerializer(serializers.Serializer):
    motivo = serializers.CharField(trim_whitespace=False)

    class LineaItem(serializers.Serializer):
        pedido_detalle_id = serializers.IntegerField()
        monto_devuelto = serializers.IntegerField(min_value=0)
        reponer_stock = serializers.BooleanField(default=True)
        ubicacion_id = serializers.IntegerField(required=False, allow_null=True)

    productos = LineaItem(many=True)

    def validate(self, data):
        productos = data.get("productos", [])
        if not productos:
            raise serializers.ValidationError(
                {"productos": "Debe seleccionar al menos una línea a devolver"}
            )
        ids = [p["pedido_detalle_id"] for p in productos]
        if len(ids) != len(set(ids)):
            raise serializers.ValidationError(
                {"productos": "No puede devolver la misma línea más de una vez"}
            )
        return data


class AjusteItemSerializer(serializers.Serializer):
    ubicacion_id = serializers.IntegerField(required=False, allow_null=True)
    cantidad = serializers.IntegerField(min_value=0)


class AjustarStockInputSerializer(serializers.Serializer):
    ajustes = AjusteItemSerializer(many=True)
    motivo = serializers.CharField(trim_whitespace=False)
    fecha = serializers.DateField(required=False)

    def validate_ajustes(self, value):
        if not value:
            raise serializers.ValidationError("Debe especificar al menos un ajuste")
        ids = [item["ubicacion_id"] for item in value]
        if len(ids) != len(set(ids)):
            raise serializers.ValidationError("No puede haber ubicaciones duplicadas")
        return value


class AjusteStockSerializer(serializers.ModelSerializer):
    ubicacion_nombre = serializers.CharField(source="ubicacion.nombre", read_only=True)
    usuario_nombre = serializers.CharField(source="usuario.username", read_only=True)

    class Meta:
        model = AjusteStock
        fields = [
            "id",
            "producto",
            "ubicacion",
            "ubicacion_nombre",
            "cantidad_anterior",
            "cantidad_nueva",
            "motivo",
            "fecha_ajuste",
            "usuario_nombre",
        ]


class PedidoDetalleSerializer(serializers.ModelSerializer):
    proveedor_nombre = serializers.CharField(source="proveedor.nombre", read_only=True)
    producto_id = serializers.IntegerField(source="producto.producto_id", read_only=True)
    devuelto = serializers.SerializerMethodField()
    monto_devuelto = serializers.SerializerMethodField()

    class Meta:
        model = PedidoDetalle
        fields = [
            "id",
            "producto_id",
            "codigo_proveedor",
            "proveedor",
            "proveedor_nombre",
            "oem",
            "nombre",
            "precio_costo",
            "porcentaje_utilidad",
            "cantidad",
            "precio_final",
            "sumar_envio",
            "cost_modifiers",
            "devuelto",
            "monto_devuelto",
        ]

    def get_devuelto(self, obj):
        return len(obj.devoluciones.all()) > 0

    def get_monto_devuelto(self, obj):
        return sum(dd.precio_unitario for dd in obj.devoluciones.all())


def obtener_pagos_pedido(pedido):
    """Retorna (pagos_data, monto_pagado, saldo_pendiente) para un Pedido."""
    if pedido.es_cotizacion:
        return [], 0, 0
    if pedido.venta_id:
        pagos_qs = list(pedido.venta.pagos.all())
        if pagos_qs:
            data = PagoVentaSerializer(pagos_qs, many=True).data
            pagado = sum(p.monto for p in pagos_qs)
            return data, pagado, max(0, pedido.monto_total - pagado)
    if pedido.es_abono:
        return [], 0, pedido.monto_total
    fallback = [
        {
            "id": None,
            "metodo_pago": pedido.metodo_pago,
            "metodo_pago_display": pedido.get_metodo_pago_display(),
            "monto": pedido.monto_total,
            "fecha_pago": pedido.fecha_creacion,
        }
    ]
    return fallback, pedido.monto_total, 0


def validar_pagos_pedido(monto_total, metodo_pago=None, pagos=None, es_abono=False, es_cotizacion=False):
    config = StoreConfig.current()
    metodos_validos = {m["code"] for m in config.active_payment_methods()}
    if metodo_pago and metodo_pago not in metodos_validos:
        raise serializers.ValidationError({
            "metodo_pago": f"Medio de pago no configurado: {metodo_pago}"
        })
    if pagos is not None:
        invalidos = [p["metodo_pago"] for p in pagos if p["metodo_pago"] not in metodos_validos]
        if invalidos:
            raise serializers.ValidationError({
                "pagos": f"Medios de pago no configurados: {', '.join(invalidos)}"
            })
        if not es_cotizacion:
            suma = sum(p["monto"] for p in pagos)
            if es_abono:
                if suma < 0:
                    raise serializers.ValidationError({
                        "pagos": "El abono no puede ser negativo."
                    })
                if suma >= monto_total:
                    raise serializers.ValidationError({
                        "pagos": f"El abono (${suma}) debe ser menor al total del pedido (${monto_total})."
                    })
            else:
                if suma != monto_total:
                    diferencia = monto_total - suma
                    signo = "faltan" if diferencia > 0 else "sobran"
                    raise serializers.ValidationError({
                        "pagos": f"La suma de los pagos (${suma}) no coincide con el total (${monto_total}). "
                                 f"{signo.capitalize()} ${abs(diferencia)}."
                    })


class PagoPedidoInputSerializer(serializers.Serializer):
    metodo_pago = serializers.CharField(max_length=2)
    monto = serializers.IntegerField(min_value=0)


class PedidoSerializer(serializers.ModelSerializer):
    detalles = PedidoDetalleSerializer(many=True, read_only=True)
    usuario_nombre = serializers.CharField(source="usuario.username", read_only=True)
    metodo_pago_display = serializers.CharField(source="get_metodo_pago_display", read_only=True)
    estado_display = serializers.CharField(source="get_estado_display", read_only=True)
    estado_documento_display = serializers.CharField(source="get_estado_documento_display", read_only=True)
    es_cotizacion = serializers.BooleanField(read_only=True)
    es_abono = serializers.BooleanField(read_only=True)
    pedido_origen = serializers.PrimaryKeyRelatedField(read_only=True, allow_null=True)
    convertido = serializers.SerializerMethodField()
    pedido_derivado_id = serializers.SerializerMethodField()
    lineas_devueltas = serializers.SerializerMethodField()
    lineas_total = serializers.SerializerMethodField()
    devuelto_parcial = serializers.SerializerMethodField()
    monto_devuelto = serializers.SerializerMethodField()
    pagos = serializers.SerializerMethodField()
    monto_pagado = serializers.SerializerMethodField()
    saldo_pendiente = serializers.SerializerMethodField()

    class Meta:
        model = Pedido
        fields = [
            "id",
            "usuario",
            "usuario_nombre",
            "nombre_cliente",
            "rut_cliente",
            "telefono_cliente",
            "monto_subtotal",
            "monto_total",
            "costo_envio",
            "metodo_pago",
            "metodo_pago_display",
            "estado",
            "estado_display",
            "estado_documento",
            "estado_documento_display",
            "persona_retiro",
            "fecha_retiro",
            "stock_descontado",
            "activo",
            "venta",
            "es_cotizacion",
            "es_abono",
            "pedido_origen",
            "convertido",
            "pedido_derivado_id",
            "fecha_creacion",
            "motivo_cancelacion",
            "lineas_devueltas",
            "lineas_total",
            "devuelto_parcial",
            "monto_devuelto",
            "pagos",
            "monto_pagado",
            "saldo_pendiente",
            "detalles",
        ]

    def get_pagos(self, obj):
        return obtener_pagos_pedido(obj)[0]

    def get_monto_pagado(self, obj):
        return obtener_pagos_pedido(obj)[1]

    def get_saldo_pendiente(self, obj):
        return obtener_pagos_pedido(obj)[2]

    def get_convertido(self, obj):
        if not obj.es_cotizacion:
            return False
        return Pedido.objects.filter(pedido_origen=obj, activo=True).exists()

    def get_pedido_derivado_id(self, obj):
        if not obj.es_cotizacion:
            return None
        derivado = (
            obj.pedidos_derivados
            .filter(activo=True)
            .order_by("id")
            .first()
        )
        return derivado.id if derivado else None

    def get_lineas_devueltas(self, obj):
        return sum(1 for d in obj.detalles.all() if len(d.devoluciones.all()) > 0)

    def get_lineas_total(self, obj):
        return len(obj.detalles.all())

    def get_devuelto_parcial(self, obj):
        total = len(obj.detalles.all())
        if total == 0:
            return False
        devueltas = self.get_lineas_devueltas(obj)
        return 0 < devueltas < total

    def get_monto_devuelto(self, obj):
        return sum(
            dd.precio_unitario
            for d in obj.detalles.all()
            for dd in d.devoluciones.all()
        )


class PedidoDetalleInputSerializer(serializers.Serializer):
    producto_id = serializers.IntegerField(required=False, allow_null=True)
    codigo_proveedor = serializers.CharField(max_length=50)
    proveedor_id = serializers.IntegerField()
    oem = serializers.CharField(max_length=50)
    nombre = serializers.CharField(max_length=200)
    precio_costo = serializers.IntegerField(min_value=0)
    porcentaje_utilidad = serializers.DecimalField(max_digits=5, decimal_places=2, min_value=Decimal(0))
    cantidad = serializers.IntegerField(min_value=1, default=1, required=False)
    sumar_envio = serializers.BooleanField(default=True)
    cost_modifiers = serializers.ListField(
        child=serializers.CharField(max_length=50),
        required=False,
        default=list,
    )


class CrearPedidoSerializer(serializers.Serializer):
    nombre_cliente = serializers.CharField(max_length=200)
    rut_cliente = serializers.CharField(max_length=20, required=False, allow_blank=True, default="")
    telefono_cliente = serializers.CharField(max_length=50)
    metodo_pago = serializers.CharField(max_length=2, required=False, allow_blank=True, default="EF")
    pagos = PagoPedidoInputSerializer(many=True, required=False)
    es_abono = serializers.BooleanField(default=False, required=False)
    items = PedidoDetalleInputSerializer(many=True)
    es_cotizacion = serializers.BooleanField(default=False)
    estado_documento = serializers.ChoiceField(
        choices=Pedido._meta.get_field("estado_documento").choices,
        default=Pedido.EstadoDocumento.SIN_BOLETEAR,
    )

    def _calcular_item(self, precio_costo, porcentaje_utilidad, costo_envio, sumar_envio=True, cost_modifiers=None):
        from decimal import ROUND_HALF_UP
        from gerenteApp.pricing import round_price, tax_multiplier
        from gerenteApp.store_extensions import apply_modifiers
        costo = apply_modifiers(Decimal(precio_costo), cost_modifiers)
        utilidad = Decimal(porcentaje_utilidad) / Decimal(100)
        base = costo * (Decimal(1) + utilidad)
        con_iva = base * tax_multiplier()
        if sumar_envio:
            con_envio = con_iva + Decimal(costo_envio)
        else:
            con_envio = con_iva
        item_total = round_price(con_envio)
        return int(base.to_integral_value(rounding=ROUND_HALF_UP)), item_total

    def validate(self, data):
        costo_envio = StoreConfig.current().default_shipping_cost
        monto_total = 0
        for item in data.get("items", []):
            cantidad = item.get("cantidad", 1)
            _, item_total = self._calcular_item(
                item["precio_costo"],
                item["porcentaje_utilidad"],
                costo_envio,
                sumar_envio=item.get("sumar_envio", True),
                cost_modifiers=item.get("cost_modifiers", []),
            )
            monto_total += item_total * cantidad

        pagos = data.get("pagos")
        metodo_pago = data.get("metodo_pago") or "EF"
        es_abono = data.get("es_abono", False)
        es_cotizacion = data.get("es_cotizacion", False)

        validar_pagos_pedido(
            monto_total=monto_total,
            metodo_pago=metodo_pago if pagos is None else None,
            pagos=pagos,
            es_abono=es_abono,
            es_cotizacion=es_cotizacion,
        )

        if pagos:
            metodo_principal = next(
                (p["metodo_pago"] for p in pagos if p["monto"] > 0),
                pagos[0]["metodo_pago"],
            )
            data["metodo_pago"] = metodo_principal
        else:
            data["metodo_pago"] = metodo_pago

        return data

    @transaction.atomic
    def create(self, validated_data):
        request = self.context["request"]
        items = validated_data["items"]
        costo_envio = StoreConfig.current().default_shipping_cost
        es_cotizacion = validated_data.get("es_cotizacion", False)
        es_abono = validated_data.get("es_abono", False) if not es_cotizacion else False
        pagos = validated_data.get("pagos")

        monto_subtotal = 0
        monto_total = 0
        for item in items:
            cantidad = item.get("cantidad", 1)
            base, item_total = self._calcular_item(
                item["precio_costo"],
                item["porcentaje_utilidad"],
                costo_envio,
                sumar_envio=item.get("sumar_envio", True),
                cost_modifiers=item.get("cost_modifiers", []),
            )
            monto_subtotal += base * cantidad
            monto_total += item_total * cantidad

        pedido = Pedido.objects.create(
            usuario=request.user,
            nombre_cliente=validated_data["nombre_cliente"],
            rut_cliente=validated_data.get("rut_cliente", ""),
            telefono_cliente=validated_data["telefono_cliente"],
            monto_subtotal=monto_subtotal,
            monto_total=monto_total,
            costo_envio=costo_envio,
            metodo_pago=validated_data["metodo_pago"],
            estado=Pedido.Estado.PENDIENTE_RETIRAR,
            estado_documento=validated_data.get("estado_documento", Pedido.EstadoDocumento.SIN_BOLETEAR),
            es_cotizacion=es_cotizacion,
            es_abono=es_abono,
        )

        for item in items:
            cantidad = item.get("cantidad", 1)
            base, item_total = self._calcular_item(
                item["precio_costo"],
                item["porcentaje_utilidad"],
                costo_envio,
                sumar_envio=item.get("sumar_envio", True),
                cost_modifiers=item.get("cost_modifiers", []),
            )
            producto = resolver_producto_por_identidad(
                item["codigo_proveedor"], item["oem"]
            )

            PedidoDetalle.objects.create(
                pedido=pedido,
                producto=producto,
                codigo_proveedor=item["codigo_proveedor"],
                proveedor_id=item["proveedor_id"],
                oem=item["oem"],
                nombre=item["nombre"],
                precio_costo=item["precio_costo"],
                porcentaje_utilidad=item["porcentaje_utilidad"],
                cantidad=cantidad,
                precio_final=item_total * cantidad,
                sumar_envio=item.get("sumar_envio", True),
                cost_modifiers=item.get("cost_modifiers", []),
            )

        if not es_cotizacion:
            from datetime import date, timedelta
            from django.db.models import Q
            from vendedorApp.models import PedidoProveedorDia, ItemPedidoProveedor

            for item in items:
                producto = resolver_producto_por_identidad(
                    item["codigo_proveedor"], item["oem"]
                )

                fecha = date.today()
                dia_hoy = PedidoProveedorDia.objects.filter(fecha=fecha).first()
                if dia_hoy and dia_hoy.finalizado:
                    fecha = date.today() + timedelta(days=1)

                dia, _ = PedidoProveedorDia.objects.get_or_create(fecha=fecha)

                if producto:
                    ItemPedidoProveedor.objects.get_or_create(
                        dia=dia,
                        producto=producto,
                        defaults={"proveedor": producto.proveedor},
                    )
                else:
                    if not ItemPedidoProveedor.objects.filter(
                        dia=dia,
                        proveedor_id=item["proveedor_id"],
                        nombre_custom=item["nombre"],
                    ).exists():
                        ItemPedidoProveedor.objects.create(
                            dia=dia,
                            producto=None,
                            proveedor_id=item["proveedor_id"],
                            nombre_custom=item["nombre"],
                            codigo_proveedor_custom=item["codigo_proveedor"],
                        )

        if not es_cotizacion:
            venta = Venta.objects.create(
                usuario=request.user,
                monto_total=monto_total,
                monto_subtotal=monto_subtotal,
                estado=Venta.Estado.COMPLETADA,
                tipo_documento=Venta.TipoDocumento.PEDIDO,
            )
            pedido.venta = venta
            pedido.save(update_fields=["venta"])
            if pagos is not None:
                for p in pagos:
                    if p["monto"] > 0:
                        PagoVenta.objects.create(
                            venta=venta,
                            metodo_pago=p["metodo_pago"],
                            monto=p["monto"],
                        )
            elif not es_abono and monto_total > 0:
                PagoVenta.objects.create(
                    venta=venta,
                    metodo_pago=pedido.metodo_pago,
                    monto=monto_total,
                )
            log_cruce(venta, actor=request.user)

        return pedido


class ItemPedidoProveedorSerializer(serializers.ModelSerializer):
    es_custom = serializers.SerializerMethodField()
    producto_id = serializers.SerializerMethodField()
    codigo_producto = serializers.SerializerMethodField()
    codigo_proveedor = serializers.SerializerMethodField()
    oem = serializers.SerializerMethodField()
    nombre = serializers.SerializerMethodField()
    precio_costo = serializers.SerializerMethodField()
    stock_actual = serializers.SerializerMethodField()
    stock_maximo = serializers.SerializerMethodField()
    proveedor_nombre = serializers.CharField(source="proveedor.nombre", read_only=True)

    class Meta:
        model = ItemPedidoProveedor
        fields = [
            "id",
            "es_custom",
            "producto_id",
            "codigo_producto",
            "codigo_proveedor",
            "oem",
            "nombre",
            "precio_costo",
            "stock_actual",
            "stock_maximo",
            "proveedor",
            "proveedor_nombre",
            "pedido",
        ]

    def get_es_custom(self, obj):
        return obj.producto is None

    def get_producto_id(self, obj):
        return obj.producto.producto_id if obj.producto else None

    def get_codigo_producto(self, obj):
        return obj.producto.codigo_producto if obj.producto else ""

    def get_codigo_proveedor(self, obj):
        return obj.producto.codigo_proveedor if obj.producto else obj.codigo_proveedor_custom

    def get_oem(self, obj):
        return obj.producto.oem if obj.producto else ""

    def get_nombre(self, obj):
        return obj.producto.nombre if obj.producto else obj.nombre_custom

    def get_precio_costo(self, obj):
        return obj.producto.precio_costo if obj.producto else 0

    def get_stock_actual(self, obj):
        return obj.producto.stock_actual if obj.producto else 0

    def get_stock_maximo(self, obj):
        return obj.producto.stock_maximo if obj.producto else 0


class PedidoProveedorDiaSerializer(serializers.ModelSerializer):
    proveedores = serializers.SerializerMethodField()

    class Meta:
        model = PedidoProveedorDia
        fields = ["id", "fecha", "finalizado", "created_at", "proveedores"]

    def get_proveedores(self, obj):
        items = obj.items.select_related("producto", "proveedor").all().order_by("proveedor__nombre")
        grouped = {}
        for item in items:
            pid = item.proveedor_id
            if pid not in grouped:
                grouped[pid] = {
                    "proveedor_id": pid,
                    "proveedor_nombre": item.proveedor.nombre,
                    "items": [],
                }
            grouped[pid]["items"].append(ItemPedidoProveedorSerializer(item).data)
        return list(grouped.values())


class PedidoProveedorDiaHistorialSerializer(serializers.ModelSerializer):
    total_items = serializers.SerializerMethodField()
    total_pedidos = serializers.SerializerMethodField()

    class Meta:
        model = PedidoProveedorDia
        fields = ["id", "fecha", "finalizado", "created_at", "total_items", "total_pedidos"]

    def get_total_items(self, obj):
        if "items" in getattr(obj, "_prefetched_objects_cache", {}):
            return len(obj.items.all())
        return obj.items.count()

    def get_total_pedidos(self, obj):
        if "items" in getattr(obj, "_prefetched_objects_cache", {}):
            return sum(1 for i in obj.items.all() if i.pedido)
        return obj.items.filter(pedido=True).count()


class AgregarItemPedidoProveedorSerializer(serializers.Serializer):
    producto_id = serializers.IntegerField(required=False)
    proveedor_id = serializers.IntegerField(required=False)
    nombre_custom = serializers.CharField(max_length=200, required=False, allow_blank=True, default="")
    codigo_proveedor_custom = serializers.CharField(max_length=50, required=False, allow_blank=True, default="")

    def validate(self, data):
        if not data.get("producto_id") and not data.get("nombre_custom"):
            raise serializers.ValidationError(
                {"nombre_custom": "Debe especificar un producto existente o un nombre personalizado"}
            )
        if not data.get("producto_id") and not data.get("proveedor_id"):
            raise serializers.ValidationError(
                {"proveedor_id": "Debe seleccionar un proveedor para un producto personalizado"}
            )
        return data


class PrecioHistoricoSerializer(serializers.ModelSerializer):
    factura_numero = serializers.SerializerMethodField()

    class Meta:
        model = PrecioHistorico
        fields = [
            "id",
            "precio_costo_anterior",
            "precio_costo_nuevo",
            "precio_venta_anterior",
            "precio_venta_nuevo",
            "fecha",
            "factura",
            "factura_numero",
        ]

    def get_factura_numero(self, obj):
        if obj.factura:
            return obj.factura.numero_factura
        return None
