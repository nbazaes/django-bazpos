from datetime import date, datetime, timedelta, timezone as dt_timezone
from decimal import Decimal
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.core.management import call_command
from django.db import IntegrityError
from django.db.models import Sum
from django.test import TestCase
from django.utils import timezone

from docker.test_utils import auth_client, create_business_groups, make_user
from gerenteApp.models import DetalleFactura, Factura, PrecioHistorico, Proveedor, StoreConfig
from vendedorApp.models import (
    Anulacion,
    AjusteStock,
    CierreCaja,
    DetalleDevolucion,
    DetalleVenta,
    Devolucion,
    ItemPedidoProveedor,
    Pedido,
    PedidoDetalle,
    PedidoProveedorDia,
    Producto,
    StockHistorico,
    StockProductoUbicacion,
    Ubicacion,
    Venta,
)
from vendedorApp.serializers import _distribute_discount, _round_total
from vendedorApp.timezone_guard import cruce_de_dia


class BaseTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        create_business_groups()
        cls.gerente = make_user("Gerente")
        cls.vendedor = make_user("Vendedor", first_name="Ana", last_name="Perez")
        cls.vendedor2 = make_user("Vendedor", first_name="Luis", last_name="Rojas")
        cls.bodeguero = make_user("Bodeguero")
        cls.proveedor = Proveedor.objects.create(
            tax_id="7654321-8", nombre="Proveedor Uno"
        )
        cls.ubicacion = Ubicacion.objects.create(nombre="Bodega Central")


class HistorialVendedorTest(BaseTest):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        for usuario in (cls.vendedor, cls.vendedor2):
            Venta.objects.create(usuario=usuario, monto_subtotal=1000, monto_total=1000)
            Pedido.objects.create(
                usuario=usuario, nombre_cliente="Cliente", telefono_cliente="123",
                monto_subtotal=1000, monto_total=1000,
            )

    def test_filtra_antes_de_paginar_y_combina_busqueda(self):
        client = auth_client(self.gerente)
        for recurso, busqueda in (("ventas", "codigo"), ("pedidos", "search")):
            with self.subTest(recurso=recurso):
                response = client.get(f"/api/{recurso}/", {
                    "vendedor": self.vendedor2.pk, "page_size": 1,
                })
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.data["count"], 1)
                self.assertEqual(response.data["results"][0]["usuario"], self.vendedor2.pk)
                response = client.get(f"/api/{recurso}/", {
                    "vendedor": self.vendedor2.pk, busqueda: "inexistente",
                })
                self.assertEqual(response.data["count"], 0)
                self.assertEqual(client.get(f"/api/{recurso}/").data["count"], 2)

    def test_opciones_incluyen_vendedores_inactivos_del_historial(self):
        self.vendedor2.is_active = False
        self.vendedor2.save(update_fields=["is_active"])
        client = auth_client(self.gerente)
        for recurso in ("ventas", "pedidos"):
            response = client.get(f"/api/{recurso}/vendedores/")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.data, [
                {"value": self.vendedor.pk, "label": "Ana Perez"},
                {"value": self.vendedor2.pk, "label": "Luis Rojas"},
            ])

    def test_filtro_y_opciones_respetan_visibilidad_de_ventas(self):
        client = auth_client(self.vendedor)
        response = client.get("/api/ventas/", {"vendedor": self.vendedor2.pk})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["count"], 0)
        response = client.get("/api/ventas/vendedores/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data, [{"value": self.vendedor.pk, "label": "Ana Perez"}])
        response = client.get("/api/pedidos/", {"vendedor": self.vendedor2.pk})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["count"], 1)

    def test_vendedor_invalido(self):
        client = auth_client(self.gerente)
        for recurso in ("ventas", "pedidos"):
            for valor in ("abc", "-1", "0"):
                with self.subTest(recurso=recurso, valor=valor):
                    self.assertEqual(client.get(f"/api/{recurso}/", {"vendedor": valor}).status_code, 400)


class ProductoModelTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        create_business_groups()
        cls.proveedor = Proveedor.objects.create(tax_id="1111111-1", nombre="Prov")

    def _create(self, **kwargs):
        data = dict(
            nombre="Producto",
            codigo_producto="PROD1",
            oem="OEM1",
            descripcion="Desc",
            precio_costo=10000,
            stock_minimo=2,
            stock_maximo=50,
            margen_utilidad=Decimal("30.00"),
            proveedor=self.proveedor,
        )
        data.update(kwargs)
        return Producto.objects.create(**data)

    def test_precio_calculated(self):
        producto = self._create()
        # costo 10000 * 1.30 = 13000 * 1.19 = 15470 -> round up to 15500
        self.assertEqual(producto.precio, 15500)

    def test_stock_actual_aggregates(self):
        producto = self._create()
        u1 = Ubicacion.objects.create(nombre="B1")
        u2 = Ubicacion.objects.create(nombre="B2")
        StockProductoUbicacion.objects.create(producto=producto, ubicacion=u1, cantidad=3)
        StockProductoUbicacion.objects.create(producto=producto, ubicacion=u2, cantidad=2)
        self.assertEqual(producto.stock_actual, 5)


class RoundAndDiscountTest(TestCase):
    def test_round_total(self):
        self.assertEqual(_round_total(899), 0)
        self.assertEqual(_round_total(900), 1000)
        self.assertEqual(_round_total(950), 1000)
        self.assertEqual(_round_total(1000), 1000)
        self.assertEqual(_round_total(1900), 2000)

    def test_distribute_discount_no_discount(self):
        items = [(1, 6000, 6000, 6000), (1, 4000, 4000, 4000)]
        result = _distribute_discount(10000, 10000, 0, items)
        self.assertEqual(result, [6000, 4000])

    def test_distribute_discount_with_discount(self):
        items = [(1, 6000, 6000, 6000), (1, 4000, 4000, 4000)]
        result = _distribute_discount(10000, 9000, 10, items)
        self.assertEqual(result, [5000, 4000])


class VentaApiTest(BaseTest):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.producto = Producto.objects.create(
            nombre="Producto A",
            codigo_producto="PA001",
            oem="OEM-A",
            descripcion="Desc A",
            precio_costo=5000,
            stock_minimo=2,
            stock_maximo=50,
            margen_utilidad=Decimal("30.00"),
            proveedor=cls.proveedor,
        )
        StockProductoUbicacion.objects.create(
            producto=cls.producto, ubicacion=cls.ubicacion, cantidad=10
        )

    def test_cotizacion_rut_opcional_busqueda_e_impresion(self):
        client = auth_client(self.vendedor)
        for datos in ({}, {"cliente_rut": ""}, {"cliente_nombre": "Ana <Comercial>", "cliente_rut": "12.345.678-5"}, {"cliente_rut": "12345678-5"}):
            with self.subTest(datos=datos):
                response = client.post("/api/ventas/", self._payload(tipo_documento="CO", **datos), format="json")
                self.assertEqual(response.status_code, 201, response.data)
                cotizacion = Venta.objects.get(pk=response.data["id"])
                self.assertEqual(cotizacion.cliente_rut, datos.get("cliente_rut", ""))
                self.assertEqual(response.data["cliente_rut"], cotizacion.cliente_rut)
                documento = client.get(f"/api/ventas/{cotizacion.pk}/documento/")
                self.assertEqual(documento.status_code, 200)
                html = documento.content.decode()
                if cotizacion.cliente_rut:
                    self.assertIn(f"RUT: {cotizacion.cliente_rut}", html)
                    for termino in ("12.345.678-5", "123456785", "12345678-5", "345678"):
                        historial = client.get("/api/ventas/", {"codigo": termino, "tipo_documento": "CO"})
                        self.assertIn(cotizacion.pk, [item["id"] for item in historial.data["results"]])
                else:
                    self.assertNotIn("RUT:", html)
                if cotizacion.cliente_nombre:
                    self.assertIn("Cliente: Ana &lt;Comercial&gt;", html)
                else:
                    self.assertNotIn("Cliente:", html)
                self.assertEqual(client.get(f"/api/ventas/{cotizacion.pk}/documento/").content, documento.content)

    def test_impresion_cotizacion_antigua_completa_cliente_sin_cambiar_contenido(self):
        cotizacion = Venta.objects.create(
            usuario=self.vendedor, monto_subtotal=1000, monto_total=1000,
            tipo_documento="CO", cliente_nombre="Ana <Comercial>",
            documento_html="<html><body><p>COTIZACION</p><hr /><p>Producto original: $1000</p></body></html>",
        )
        client = auth_client(self.vendedor)
        response = client.get(f"/api/ventas/{cotizacion.pk}/documento/")
        self.assertContains(response, "Cliente: Ana &lt;Comercial&gt;", html=False)
        self.assertContains(response, "Producto original: $1000", html=False)
        self.assertNotContains(response, "RUT:")
        self.assertEqual(client.get(f"/api/ventas/{cotizacion.pk}/documento/").content, response.content)

    def _payload(self, cantidad=2, precio=None, total=None, **kwargs):
        precio = precio or self.producto.precio
        total = total if total is not None else precio * cantidad
        data = {
            "productos": [
                {
                    "producto_id": self.producto.producto_id,
                    "cantidad": cantidad,
                    "precio": precio,
                }
            ],
            "total": total,
            "monto_subtotal": total,
        }
        data.update(kwargs)
        return data

    def test_descuento_limites_y_ausencia_de_efectos_al_rechazar(self):
        from gerenteApp.models import PoliticaDescuentoUsuario
        from vendedorApp.models import PagoVenta, StockHistorico
        PoliticaDescuentoUsuario.objects.create(usuario=self.vendedor, descuento_maximo_porcentaje=10)
        for tipo in ("VE", "CO"):
            with self.subTest(tipo=tipo):
                counts = (Venta.objects.count(), PagoVenta.objects.count(), StockHistorico.objects.count())
                stock = StockProductoUbicacion.objects.get(producto=self.producto).cantidad
                response = auth_client(self.vendedor).post("/api/ventas/", self._payload(
                    descuento_porcentaje=11, monto_subtotal=10000, total=8000, tipo_documento=tipo,
                ), format="json")
                self.assertEqual(response.status_code, 400, response.data)
                self.assertIn("descuento_porcentaje", response.data)
                self.assertEqual(counts, (Venta.objects.count(), PagoVenta.objects.count(), StockHistorico.objects.count()))
                self.assertEqual(StockProductoUbicacion.objects.get(producto=self.producto).cantidad, stock)
                for descuento, total in ((0, 10000), (10, 9000)):
                    response = auth_client(self.vendedor).post("/api/ventas/", self._payload(
                        cantidad=1, descuento_porcentaje=descuento, monto_subtotal=10000, total=total, tipo_documento=tipo,
                    ), format="json")
                    self.assertEqual(response.status_code, 201, response.data)

    def test_descuento_cero_predeterminado_y_validacion_de_rango(self):
        for descuento in (1, -1, 101, 2.5):
            with self.subTest(descuento=descuento):
                response = auth_client(self.vendedor).post("/api/ventas/", self._payload(descuento_porcentaje=descuento), format="json")
                self.assertEqual(response.status_code, 400, response.data)
                self.assertIn("descuento_porcentaje", response.data)

    def test_descuento_exencion_gestion_y_limite_100(self):
        from gerenteApp.models import PoliticaDescuentoUsuario
        from docker.test_utils import make_superuser
        encargado = make_user("Encargado")
        superuser = make_superuser()
        PoliticaDescuentoUsuario.objects.create(usuario=self.vendedor, descuento_maximo_porcentaje=100)
        for user in (self.gerente, encargado, superuser, self.vendedor):
            response = auth_client(user).post("/api/ventas/", self._payload(
                cantidad=1, descuento_porcentaje=100, monto_subtotal=10000, total=0,
            ), format="json")
            self.assertEqual(response.status_code, 201, response.data)

    def test_cotizacion_historica_conserva_descuento_pero_conversion_valida_limite_vigente(self):
        from gerenteApp.models import PoliticaDescuentoUsuario
        politica = PoliticaDescuentoUsuario.objects.create(usuario=self.vendedor, descuento_maximo_porcentaje=20)
        client = auth_client(self.vendedor)
        payload = self._payload(cantidad=1, descuento_porcentaje=20, monto_subtotal=10000, total=8000)
        response = client.post("/api/ventas/", {**payload, "tipo_documento": "CO"}, format="json")
        self.assertEqual(response.status_code, 201, response.data)
        cotizacion_id = response.data["id"]
        politica.descuento_maximo_porcentaje = 10
        politica.save()
        response = client.post("/api/ventas/", {**payload, "venta_origen": cotizacion_id}, format="json")
        self.assertEqual(response.status_code, 400, response.data)
        self.assertEqual(Venta.objects.get(pk=cotizacion_id).descuento_porcentaje, 20)
        response = client.post("/api/ventas/", {**payload, "descuento_porcentaje": 10, "total": 9000, "venta_origen": cotizacion_id}, format="json")
        self.assertEqual(response.status_code, 201, response.data)

    def test_bodeguero_tambien_respeta_limite_individual(self):
        response = auth_client(self.bodeguero).post("/api/ventas/", self._payload(descuento_porcentaje=10, monto_subtotal=10000, total=9000), format="json")
        self.assertEqual(response.status_code, 400, response.data)
        self.assertIn("descuento_porcentaje", response.data)

    def test_create_venta(self):
        resp = auth_client(self.vendedor).post(
            "/api/ventas/", self._payload(), format="json"
        )
        self.assertEqual(resp.status_code, 201)
        venta = Venta.objects.get(id=resp.data["id"])
        self.assertEqual(venta.estado, Venta.Estado.COMPLETADA)
        self.assertEqual(venta.detalleventa_set.count(), 1)
        detalle = venta.detalleventa_set.first()
        self.assertEqual(detalle.cantidad, 2)
        self.assertEqual(detalle.subtotal, self.producto.precio)

    def test_create_venta_insufficient_stock(self):
        resp = auth_client(self.vendedor).post(
            "/api/ventas/", self._payload(cantidad=50), format="json"
        )
        self.assertEqual(resp.status_code, 400)

    def test_create_venta_rechaza_stock_negativo(self):
        producto = Producto.objects.create(
            nombre="Producto Negativo", codigo_producto="PNEG1", oem="OEM-NEG",
            descripcion="Desc", precio_costo=5000, stock_minimo=2,
            stock_maximo=50, margen_utilidad=Decimal("30.00"),
            proveedor=self.proveedor,
        )
        StockProductoUbicacion.objects.create(
            producto=producto, ubicacion=self.ubicacion, cantidad=-1
        )
        payload = {
            "productos": [
                {
                    "producto_id": producto.producto_id,
                    "cantidad": 1,
                    "precio": producto.precio,
                }
            ],
            "total": producto.precio,
            "monto_subtotal": producto.precio,
        }
        resp = auth_client(self.vendedor).post(
            "/api/ventas/", payload, format="json"
        )
        self.assertEqual(resp.status_code, 400)

    def test_create_venta_discount_mismatch(self):
        payload = self._payload(
            descuento_porcentaje=10,
            total=8999,
            monto_subtotal=10000,
        )
        resp = auth_client(self.vendedor).post("/api/ventas/", payload, format="json")
        self.assertEqual(resp.status_code, 400)

    def test_validar_stock_ok(self):
        resp = auth_client(self.vendedor).post(
            "/api/ventas/validar-stock/",
            {"productos": [{"producto_id": self.producto.producto_id, "cantidad": 5}]},
            format="json",
        )
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.data["stock_valido"])

    def test_validar_stock_insufficient(self):
        resp = auth_client(self.vendedor).post(
            "/api/ventas/validar-stock/",
            {"productos": [{"producto_id": self.producto.producto_id, "cantidad": 50}]},
            format="json",
        )
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(resp.data["stock_valido"])

    def test_validar_stock_product_not_found(self):
        resp = auth_client(self.vendedor).post(
            "/api/ventas/validar-stock/",
            {"productos": [{"producto_id": 999999, "cantidad": 1}]},
            format="json",
        )
        self.assertEqual(resp.status_code, 404)

    def test_vendedor_sees_only_own_ventas(self):
        auth_client(self.vendedor).post("/api/ventas/", self._payload(), format="json")
        auth_client(self.vendedor2).post("/api/ventas/", self._payload(), format="json")

        own = auth_client(self.vendedor).get("/api/ventas/")
        self.assertEqual(own.data["count"], 1)

        all_ventas = auth_client(self.gerente).get("/api/ventas/")
        self.assertEqual(all_ventas.data["count"], 2)

    def test_gerente_sees_ventas_of_others(self):
        auth_client(self.vendedor).post("/api/ventas/", self._payload(), format="json")
        resp = auth_client(self.gerente).get("/api/ventas/")
        self.assertEqual(resp.data["count"], 1)
        self.assertEqual(resp.data["results"][0]["usuario_nombre"], self.vendedor.username)

    def test_create_venta_con_pago_simple(self):
        total = self.producto.precio * 2
        payload = self._payload(pagos=[{"metodo_pago": "TJ", "monto": total}], documento="FA")
        resp = auth_client(self.vendedor).post("/api/ventas/", payload, format="json")
        self.assertEqual(resp.status_code, 201)
        venta = Venta.objects.get(id=resp.data["id"])
        self.assertEqual(venta.documento, Venta.Documento.FACTURA)
        pagos = list(venta.pagos.all())
        self.assertEqual(len(pagos), 1)
        self.assertEqual(pagos[0].metodo_pago, Venta.MetodoPago.TARJETA)
        self.assertEqual(pagos[0].monto, total)

    def test_create_venta_pago_mixto(self):
        total = self.producto.precio * 2
        mitad = total // 2
        payload = self._payload(
            pagos=[
                {"metodo_pago": "EF", "monto": mitad},
                {"metodo_pago": "TJ", "monto": total - mitad},
            ]
        )
        resp = auth_client(self.vendedor).post("/api/ventas/", payload, format="json")
        self.assertEqual(resp.status_code, 201)
        venta = Venta.objects.get(id=resp.data["id"])
        self.assertEqual(venta.pagos.count(), 2)
        self.assertEqual(
            venta.pagos.aggregate(total=Sum("monto"))["total"], total
        )

    def test_create_venta_pago_cheque(self):
        total = self.producto.precio * 2
        payload = self._payload(pagos=[{"metodo_pago": "CH", "monto": total}])
        resp = auth_client(self.vendedor).post("/api/ventas/", payload, format="json")
        self.assertEqual(resp.status_code, 201)
        venta = Venta.objects.get(id=resp.data["id"])
        self.assertEqual(venta.pagos.first().metodo_pago, Venta.MetodoPago.CHEQUE)

    def test_create_venta_pago_mixto_suma_incorrecta(self):
        total = self.producto.precio * 2
        payload = self._payload(
            pagos=[
                {"metodo_pago": "EF", "monto": 1000},
                {"metodo_pago": "TJ", "monto": 1000},
            ]
        )
        resp = auth_client(self.vendedor).post("/api/ventas/", payload, format="json")
        self.assertEqual(resp.status_code, 400)
        self.assertIn("pagos", resp.data)
        self.assertIn("no coincide", str(resp.data["pagos"]))

    def test_create_venta_sin_pagos_default_efectivo(self):
        resp = auth_client(self.vendedor).post("/api/ventas/", self._payload(), format="json")
        self.assertEqual(resp.status_code, 201)
        venta = Venta.objects.get(id=resp.data["id"])
        pago = venta.pagos.get()
        self.assertEqual(pago.metodo_pago, Venta.MetodoPago.EFECTIVO)
        self.assertEqual(pago.monto, venta.monto_total)

    def test_cotizacion_marca_convertida_con_venta_derivada(self):
        total = self.producto.precio * 2
        resp = auth_client(self.vendedor).post(
            "/api/ventas/", self._payload(tipo_documento="CO"), format="json"
        )
        self.assertEqual(resp.status_code, 201)
        cotizacion_id = resp.data["id"]

        detail = auth_client(self.vendedor).get(f"/api/ventas/{cotizacion_id}/")
        self.assertFalse(detail.data["convertido"])
        self.assertIsNone(detail.data["venta_derivada_id"])

        sale = auth_client(self.vendedor).post(
            "/api/ventas/",
            self._payload(
                tipo_documento="VE",
                venta_origen=cotizacion_id,
                pagos=[{"metodo_pago": "EF", "monto": total}],
            ),
            format="json",
        )
        self.assertEqual(sale.status_code, 201)
        sale_id = sale.data["id"]

        detail = auth_client(self.vendedor).get(f"/api/ventas/{cotizacion_id}/")
        self.assertTrue(detail.data["convertido"])
        self.assertEqual(detail.data["venta_derivada_id"], sale_id)

    def test_cotizacion_no_puede_convertirse_dos_veces(self):
        total = self.producto.precio * 2
        resp = auth_client(self.vendedor).post(
            "/api/ventas/", self._payload(tipo_documento="CO"), format="json"
        )
        cotizacion_id = resp.data["id"]

        payload = self._payload(
            tipo_documento="VE",
            venta_origen=cotizacion_id,
            pagos=[{"metodo_pago": "EF", "monto": total}],
        )
        self.assertEqual(
            auth_client(self.vendedor).post("/api/ventas/", payload, format="json").status_code,
            201,
        )
        dup = auth_client(self.vendedor).post("/api/ventas/", payload, format="json")
        self.assertEqual(dup.status_code, 400)
        self.assertIn("ya fue convertida", str(dup.data))

    def test_create_venta_producto_no_existe(self):
        payload = {
            "productos": [{"producto_id": 999999, "cantidad": 1, "precio": 1000}],
            "total": 1000,
        }
        resp = auth_client(self.vendedor).post("/api/ventas/", payload, format="json")
        self.assertEqual(resp.status_code, 400)

    def test_venta_idempotente_misma_clave(self):
        client = auth_client(self.vendedor)
        payload = self._payload(idempotencia_key="clave-unica-1234")
        r1 = client.post("/api/ventas/", payload, format="json")
        r2 = client.post("/api/ventas/", payload, format="json")
        self.assertEqual(r1.status_code, 201)
        self.assertEqual(r2.status_code, 201)
        self.assertEqual(r1.data["id"], r2.data["id"])
        self.assertEqual(Venta.objects.count(), 1)
        stock = StockProductoUbicacion.objects.get(
            producto=self.producto, ubicacion=self.ubicacion
        )
        self.assertEqual(stock.cantidad, 10 - 2)

    def test_venta_claves_distintas_generan_ventas_distintas(self):
        client = auth_client(self.vendedor)
        r1 = client.post(
            "/api/ventas/", self._payload(idempotencia_key="clave-a"), format="json"
        )
        r2 = client.post(
            "/api/ventas/", self._payload(idempotencia_key="clave-b"), format="json"
        )
        self.assertNotEqual(r1.data["id"], r2.data["id"])
        self.assertEqual(Venta.objects.count(), 2)

    def test_por_clave_devuelve_venta(self):
        clave = "clave-por-clave-1"
        client = auth_client(self.vendedor)
        r = client.post(
            "/api/ventas/", self._payload(idempotencia_key=clave), format="json"
        )
        self.assertEqual(r.status_code, 201)
        resp = client.get(f"/api/ventas/por-clave/{clave}/")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["id"], r.data["id"])

    def test_por_clave_desconocida_404(self):
        resp = auth_client(self.vendedor).get(
            "/api/ventas/por-clave/clave-inexistente/"
        )
        self.assertEqual(resp.status_code, 404)


class VentaStockActionsTest(BaseTest):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.producto = Producto.objects.create(
            nombre="Producto B",
            codigo_producto="PB001",
            oem="OEM-B",
            descripcion="Desc B",
            precio_costo=5000,
            stock_minimo=2,
            stock_maximo=50,
            margen_utilidad=Decimal("30.00"),
            proveedor=cls.proveedor,
        )
        StockProductoUbicacion.objects.create(
            producto=cls.producto, ubicacion=cls.ubicacion, cantidad=10
        )

    def _crear_venta(self):
        resp = auth_client(self.vendedor).post(
            "/api/ventas/",
            {
                "productos": [
                    {
                        "producto_id": self.producto.producto_id,
                        "cantidad": 2,
                        "precio": self.producto.precio,
                    }
                ],
                "total": self.producto.precio * 2,
            },
            format="json",
        )
        return resp.data["id"]

    def test_deducir_stock(self):
        venta_id = self._crear_venta()
        resp = auth_client(self.vendedor).post(
            f"/api/ventas/{venta_id}/deducir-stock/",
            {
                "deducciones": [
                    {
                        "producto_id": self.producto.producto_id,
                        "ubicacion_id": self.ubicacion.id,
                        "cantidad": 2,
                    }
                ]
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 200)
        stock = StockProductoUbicacion.objects.get(
            producto=self.producto, ubicacion=self.ubicacion
        )
        self.assertEqual(stock.cantidad, 8)

    def test_deducir_stock_insufficient(self):
        venta_id = self._crear_venta()
        resp = auth_client(self.vendedor).post(
            f"/api/ventas/{venta_id}/deducir-stock/",
            {
                "deducciones": [
                    {
                        "producto_id": self.producto.producto_id,
                        "ubicacion_id": self.ubicacion.id,
                        "cantidad": 50,
                    }
                ]
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400)

    def test_deducir_stock_mixto(self):
        u2 = Ubicacion.objects.create(nombre="Bodega Norte")
        StockProductoUbicacion.objects.create(
            producto=self.producto, ubicacion=u2, cantidad=5
        )
        venta_id = self._crear_venta()
        resp = auth_client(self.vendedor).post(
            f"/api/ventas/{venta_id}/deducir-stock/",
            {
                "deducciones": [
                    {
                        "producto_id": self.producto.producto_id,
                        "ubicacion_id": self.ubicacion.id,
                        "cantidad": 1,
                    },
                    {
                        "producto_id": self.producto.producto_id,
                        "ubicacion_id": u2.id,
                        "cantidad": 1,
                    },
                ]
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 200)
        stock1 = StockProductoUbicacion.objects.get(
            producto=self.producto, ubicacion=self.ubicacion
        )
        stock2 = StockProductoUbicacion.objects.get(
            producto=self.producto, ubicacion=u2
        )
        self.assertEqual(stock1.cantidad, 9)
        self.assertEqual(stock2.cantidad, 4)

    def test_deducir_stock_sin_ubicacion(self):
        StockProductoUbicacion.objects.create(
            producto=self.producto, ubicacion=None, cantidad=5
        )
        venta_id = self._crear_venta()
        resp = auth_client(self.vendedor).post(
            f"/api/ventas/{venta_id}/deducir-stock/",
            {
                "deducciones": [
                    {
                        "producto_id": self.producto.producto_id,
                        "ubicacion_id": None,
                        "cantidad": 2,
                    }
                ]
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 200)
        stock = StockProductoUbicacion.objects.get(
            producto=self.producto, ubicacion=None
        )
        self.assertEqual(stock.cantidad, 3)

    def test_stock_sin_ubicacion_no_permite_duplicados(self):
        StockProductoUbicacion.objects.create(
            producto=self.producto, ubicacion=None, cantidad=5
        )
        with self.assertRaises(IntegrityError):
            StockProductoUbicacion.objects.create(
                producto=self.producto, ubicacion=None, cantidad=3
            )

    def test_deducir_stock_over_deduction(self):
        venta_id = self._crear_venta()
        resp = auth_client(self.vendedor).post(
            f"/api/ventas/{venta_id}/deducir-stock/",
            {
                "deducciones": [
                    {
                        "producto_id": self.producto.producto_id,
                        "ubicacion_id": self.ubicacion.id,
                        "cantidad": 2,
                    },
                    {
                        "producto_id": self.producto.producto_id,
                        "ubicacion_id": self.ubicacion.id,
                        "cantidad": 1,
                    },
                ]
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400)

    def test_venta_creacion_descarta_stock(self):
        resp = auth_client(self.vendedor).post(
            "/api/ventas/",
            {
                "productos": [
                    {
                        "producto_id": self.producto.producto_id,
                        "cantidad": 2,
                        "precio": self.producto.precio,
                    }
                ],
                "total": self.producto.precio * 2,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201)
        venta = Venta.objects.get(id=resp.data["id"])
        stock = StockProductoUbicacion.objects.get(
            producto=self.producto, ubicacion=self.ubicacion
        )
        self.assertEqual(stock.cantidad, 8)
        self.assertEqual(
            venta.deduccion_original,
            {str(self.producto.producto_id): {str(self.ubicacion.id): 2}},
        )

    def test_venta_creacion_descarta_stock_multi_ubicacion(self):
        u2 = Ubicacion.objects.create(nombre="Bodega Norte")
        StockProductoUbicacion.objects.create(
            producto=self.producto, ubicacion=u2, cantidad=5
        )
        venta_id = self._crear_venta()
        venta = Venta.objects.get(id=venta_id)
        stock1 = StockProductoUbicacion.objects.get(
            producto=self.producto, ubicacion=self.ubicacion
        )
        stock2 = StockProductoUbicacion.objects.get(
            producto=self.producto, ubicacion=u2
        )
        self.assertEqual(stock1.cantidad, 8)
        self.assertEqual(stock2.cantidad, 5)
        self.assertEqual(
            venta.deduccion_original,
            {str(self.producto.producto_id): {str(self.ubicacion.id): 2}},
        )
        detalle = DetalleVenta.objects.get(
            venta_id=venta_id, producto=self.producto
        )
        self.assertEqual(detalle.ubicacion_id, self.ubicacion.id)

    def test_venta_sin_deducir_stock_queda_descontada(self):
        venta_id = self._crear_venta()
        stock = StockProductoUbicacion.objects.get(
            producto=self.producto, ubicacion=self.ubicacion
        )
        self.assertEqual(stock.cantidad, 8)
        venta = Venta.objects.get(id=venta_id)
        self.assertIn(str(self.producto.producto_id), venta.deduccion_original)

    def test_ubicaciones_para_deducir(self):
        u2 = Ubicacion.objects.create(nombre="Bodega Norte")
        StockProductoUbicacion.objects.create(
            producto=self.producto, ubicacion=u2, cantidad=4
        )
        venta_id = self._crear_venta()
        resp = auth_client(self.vendedor).get(
            f"/api/ventas/{venta_id}/ubicaciones-para-deducir/"
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(resp.data), 1)
        self.assertEqual(len(resp.data[0]["ubicaciones"]), 2)
        stocks = {u["id"]: u["stock"] for u in resp.data[0]["ubicaciones"]}
        self.assertEqual(stocks[self.ubicacion.id], 10)
        self.assertEqual(stocks[u2.id], 4)

    def test_ubicaciones_para_deducir_incluye_stock_sin_ubicacion(self):
        u2 = Ubicacion.objects.create(nombre="Bodega Norte")
        StockProductoUbicacion.objects.create(
            producto=self.producto, ubicacion=u2, cantidad=4
        )
        StockProductoUbicacion.objects.create(
            producto=self.producto, ubicacion=None, cantidad=3
        )
        venta_id = self._crear_venta()
        resp = auth_client(self.vendedor).get(
            f"/api/ventas/{venta_id}/ubicaciones-para-deducir/"
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(resp.data), 1)
        self.assertEqual(len(resp.data[0]["ubicaciones"]), 3)
        stocks = {u["id"]: u["stock"] for u in resp.data[0]["ubicaciones"]}
        self.assertEqual(stocks[self.ubicacion.id], 10)
        self.assertEqual(stocks[u2.id], 4)
        self.assertEqual(stocks[None], 3)
        self.assertEqual(resp.data[0]["ubicaciones"][0]["id"], self.ubicacion.id)

    def test_deducir_stock_reenasigna_desde_sin_ubicacion(self):
        StockProductoUbicacion.objects.create(
            producto=self.producto, ubicacion=None, cantidad=50
        )
        u2 = Ubicacion.objects.create(nombre="Bodega Norte")
        StockProductoUbicacion.objects.create(
            producto=self.producto, ubicacion=u2, cantidad=5
        )
        venta_id = self._crear_venta()
        venta = Venta.objects.get(id=venta_id)
        stock_none = StockProductoUbicacion.objects.get(
            producto=self.producto, ubicacion=None
        )
        self.assertEqual(stock_none.cantidad, 48)
        self.assertEqual(
            venta.deduccion_original,
            {str(self.producto.producto_id): {"None": 2}},
        )
        resp = auth_client(self.vendedor).post(
            f"/api/ventas/{venta_id}/deducir-stock/",
            {
                "deducciones": [
                    {
                        "producto_id": self.producto.producto_id,
                        "ubicacion_id": self.ubicacion.id,
                        "cantidad": 2,
                    }
                ]
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 200)
        stock_none.refresh_from_db()
        stock_u = StockProductoUbicacion.objects.get(
            producto=self.producto, ubicacion=self.ubicacion
        )
        self.assertEqual(stock_none.cantidad, 50)
        self.assertEqual(stock_u.cantidad, 8)
        venta.refresh_from_db()
        self.assertEqual(
            venta.deduccion_original,
            {str(self.producto.producto_id): {str(self.ubicacion.id): 2}},
        )

    def test_deducir_stock_sin_ubicacion_explicita(self):
        StockProductoUbicacion.objects.create(
            producto=self.producto, ubicacion=None, cantidad=50
        )
        venta_id = self._crear_venta()
        resp = auth_client(self.vendedor).post(
            f"/api/ventas/{venta_id}/deducir-stock/",
            {
                "deducciones": [
                    {
                        "producto_id": self.producto.producto_id,
                        "ubicacion_id": None,
                        "cantidad": 2,
                    }
                ]
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 200)
        stock_none = StockProductoUbicacion.objects.get(
            producto=self.producto, ubicacion=None
        )
        self.assertEqual(stock_none.cantidad, 48)

    def test_documento_html(self):
        venta_id = self._crear_venta()
        resp = auth_client(self.vendedor).get(f"/api/ventas/{venta_id}/documento/")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp["Content-Type"].split(";")[0], "text/html")
        content = resp.content.decode()
        self.assertIn("COMPROBANTE DE VENTA", content)
        self.assertIn("Cant.", content)
        self.assertIn("Descripción", content)
        self.assertIn("P. Unit.", content)
        self.assertIn("Total", content)
        self.assertIn(f"${self.producto.precio}", content)

    def test_documento_html_cotizacion(self):
        resp_co = auth_client(self.vendedor).post(
            "/api/ventas/",
            {
                "productos": [
                    {
                        "producto_id": self.producto.producto_id,
                        "cantidad": 3,
                        "precio": self.producto.precio,
                    }
                ],
                "total": self.producto.precio * 3,
                "tipo_documento": "CO",
            },
            format="json",
        )
        cotizacion_id = resp_co.data["id"]
        resp = auth_client(self.vendedor).get(f"/api/ventas/{cotizacion_id}/documento/")
        self.assertEqual(resp.status_code, 200)
        content = resp.content.decode()
        self.assertIn("COTIZACION", content)
        self.assertIn("Cant.", content)
        self.assertIn("P. Unit.", content)
        self.assertIn("Total", content)
        self.assertIn(f"${self.producto.precio}", content)

    def test_documento_html_usa_zona_horaria_tienda_en_venta_y_cotizacion(self):
        config = StoreConfig.current()
        config.timezone = "America/Santiago"
        config.save(update_fields=["timezone"])

        # 2026-06-15 18:30 UTC -> 14:30 en America/Santiago (UTC-4 en invierno)
        fecha_utc = datetime(2026, 6, 15, 18, 30, tzinfo=dt_timezone.utc)
        venta_id = self._crear_venta()
        Venta.objects.filter(pk=venta_id).update(fecha_venta=fecha_utc, documento_html="")

        resp_co = auth_client(self.vendedor).post(
            "/api/ventas/",
            {
                "productos": [
                    {
                        "producto_id": self.producto.producto_id,
                        "cantidad": 1,
                        "precio": self.producto.precio,
                    }
                ],
                "total": self.producto.precio,
                "tipo_documento": "CO",
            },
            format="json",
        )
        cotizacion_id = resp_co.data["id"]
        Venta.objects.filter(pk=cotizacion_id).update(fecha_venta=fecha_utc, documento_html="")

        for doc_id in (venta_id, cotizacion_id):
            resp = auth_client(self.vendedor).get(f"/api/ventas/{doc_id}/documento/")
            self.assertEqual(resp.status_code, 200)
            content = resp.content.decode()
            self.assertIn('<p class="date">15/06/2026 14:30</p>', content)
            self.assertNotIn("15/06/2026 18:30", content)

    def test_documento_html_cacheado_con_hora_utc_se_corrige_sin_alterar_contenido(self):
        config = StoreConfig.current()
        config.timezone = "America/Santiago"
        config.save(update_fields=["timezone"])

        # 2026-12-11 12:41 UTC -> 09:41 en America/Santiago (UTC-3 en verano)
        fecha_utc = datetime(2026, 12, 11, 12, 41, tzinfo=dt_timezone.utc)
        venta = Venta.objects.create(
            usuario=self.vendedor,
            monto_subtotal=1000,
            monto_total=1000,
            tipo_documento="VE",
            fecha_venta=fecha_utc,
            documento_html=(
                '<html><body><p class="subtitle">COMPROBANTE DE VENTA</p>'
                '<p class="date">11/12/2026 12:41</p>'
                '<hr /><p>Producto historico: $1000</p></body></html>'
            ),
        )

        resp = auth_client(self.vendedor).get(f"/api/ventas/{venta.pk}/documento/")
        self.assertEqual(resp.status_code, 200)
        content = resp.content.decode()
        self.assertIn('<p class="date">11/12/2026 09:41</p>', content)
        self.assertNotIn("11/12/2026 12:41", content)
        self.assertIn("Producto historico: $1000", content)
        venta.refresh_from_db()
        self.assertIn('<p class="date">11/12/2026 09:41</p>', venta.documento_html)


class AnularDevolverTest(BaseTest):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.producto = Producto.objects.create(
            nombre="Producto C",
            codigo_producto="PC001",
            oem="OEM-C",
            descripcion="Desc C",
            precio_costo=5000,
            stock_minimo=2,
            stock_maximo=50,
            margen_utilidad=Decimal("30.00"),
            proveedor=cls.proveedor,
        )
        StockProductoUbicacion.objects.create(
            producto=cls.producto, ubicacion=cls.ubicacion, cantidad=10
        )

    def _crear_venta(self, cantidad=2):
        resp = auth_client(self.vendedor).post(
            "/api/ventas/",
            {
                "productos": [
                    {
                        "producto_id": self.producto.producto_id,
                        "cantidad": cantidad,
                        "precio": self.producto.precio,
                    }
                ],
                "total": self.producto.precio * cantidad,
            },
            format="json",
        )
        return resp.data["id"]

    def test_anular_restaura_stock(self):
        venta_id = self._crear_venta()
        stock = StockProductoUbicacion.objects.get(
            producto=self.producto, ubicacion=self.ubicacion
        )
        stock.cantidad = 8
        stock.save()

        resp = auth_client(self.gerente).post(
            f"/api/ventas/{venta_id}/anular/",
            {
                "motivo": "Error de caja",
                "restauraciones": [
                    {
                        "producto_id": self.producto.producto_id,
                        "ubicacion_id": self.ubicacion.id,
                        "cantidad": 2,
                    }
                ],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201)
        venta = Venta.objects.get(id=venta_id)
        self.assertEqual(venta.estado, Venta.Estado.CANCELADA)
        self.assertTrue(Anulacion.objects.filter(venta=venta).exists())
        stock.refresh_from_db()
        self.assertEqual(stock.cantidad, 10)

    def test_anular_ya_anulada(self):
        venta_id = self._crear_venta()
        client = auth_client(self.gerente)
        payload = {
            "motivo": "Error",
            "restauraciones": [
                {
                    "producto_id": self.producto.producto_id,
                    "ubicacion_id": self.ubicacion.id,
                    "cantidad": 2,
                }
            ],
        }
        client.post(f"/api/ventas/{venta_id}/anular/", payload, format="json")
        resp = client.post(f"/api/ventas/{venta_id}/anular/", payload, format="json")
        self.assertEqual(resp.status_code, 400)

    def test_anular_bloquea_venta_de_otro_dia(self):
        venta = Venta.objects.create(
            usuario=self.vendedor,
            monto_total=9000,
            monto_subtotal=9000,
            estado=Venta.Estado.COMPLETADA,
            fecha_venta=timezone.now() - timedelta(days=1),
        )
        resp = auth_client(self.gerente).post(
            f"/api/ventas/{venta.id}/anular/",
            {
                "motivo": "Error de caja",
                "restauraciones": [
                    {
                        "producto_id": self.producto.producto_id,
                        "ubicacion_id": self.ubicacion.id,
                        "cantidad": 2,
                    }
                ],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400)
        venta.refresh_from_db()
        self.assertEqual(venta.estado, Venta.Estado.COMPLETADA)
        self.assertFalse(Anulacion.objects.filter(venta=venta).exists())

    def test_anular_requiere_todos_los_productos(self):
        venta_id = self._crear_venta()
        resp = auth_client(self.gerente).post(
            f"/api/ventas/{venta_id}/anular/",
            {"motivo": "Error", "restauraciones": []},
            format="json",
        )
        self.assertEqual(resp.status_code, 400)

    def test_devolver(self):
        venta_id = self._crear_venta()
        resp = auth_client(self.gerente).post(
            f"/api/ventas/{venta_id}/devolver/",
            {
                "motivo": "Cliente devolvió",
                "productos": [
                    {
                        "producto_id": self.producto.producto_id,
                        "cantidad": 1,
                        "reponer_stock": True,
                        "ubicacion_id": self.ubicacion.id,
                    }
                ],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201)
        devolucion = Devolucion.objects.get(id=resp.data["id"])
        self.assertEqual(devolucion.monto_devuelto, self.producto.precio)
        self.assertTrue(
            DetalleDevolucion.objects.filter(devolucion=devolucion).exists()
        )

    def test_devolver_excede_disponible(self):
        venta_id = self._crear_venta(cantidad=2)
        resp = auth_client(self.gerente).post(
            f"/api/ventas/{venta_id}/devolver/",
            {
                "motivo": "Devolución",
                "productos": [
                    {
                        "producto_id": self.producto.producto_id,
                        "cantidad": 3,
                        "reponer_stock": False,
                    }
                ],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400)

    def test_devolver_reponer_sin_ubicacion(self):
        venta_id = self._crear_venta()
        resp = auth_client(self.gerente).post(
            f"/api/ventas/{venta_id}/devolver/",
            {
                "motivo": "Devolución",
                "productos": [
                    {
                        "producto_id": self.producto.producto_id,
                        "cantidad": 1,
                        "reponer_stock": True,
                    }
                ],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400)

    def test_devolver_monto_editado(self):
        venta_id = self._crear_venta()
        resp = auth_client(self.gerente).post(
            f"/api/ventas/{venta_id}/devolver/",
            {
                "motivo": "Devolución con reintegro parcial",
                "productos": [
                    {
                        "producto_id": self.producto.producto_id,
                        "cantidad": 1,
                        "reponer_stock": False,
                        "monto_devuelto": 5000,
                    }
                ],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.data)
        devolucion = Devolucion.objects.get(id=resp.data["id"])
        self.assertEqual(devolucion.monto_devuelto, 5000)
        dd = DetalleDevolucion.objects.get(devolucion=devolucion)
        self.assertEqual(dd.precio_unitario, 5000)
        self.assertEqual(dd.nombre, self.producto.nombre)

    def test_devolver_monto_excede_valor(self):
        venta_id = self._crear_venta()
        resp = auth_client(self.gerente).post(
            f"/api/ventas/{venta_id}/devolver/",
            {
                "motivo": "Devolución",
                "productos": [
                    {
                        "producto_id": self.producto.producto_id,
                        "cantidad": 1,
                        "reponer_stock": False,
                        "monto_devuelto": self.producto.precio + 1000,
                    }
                ],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400)

    def test_devolver_parcial_dos_veces(self):
        venta_id = self._crear_venta()
        client = auth_client(self.gerente)
        payload = {
            "motivo": "Devolución parcial",
            "productos": [
                {
                    "producto_id": self.producto.producto_id,
                    "cantidad": 1,
                    "reponer_stock": False,
                }
            ],
        }
        resp = client.post(
            f"/api/ventas/{venta_id}/devolver/", payload, format="json"
        )
        self.assertEqual(resp.status_code, 201, resp.data)

        resp = client.get(f"/api/ventas/{venta_id}/")
        self.assertEqual(resp.data["monto_devuelto"], self.producto.precio)
        self.assertEqual(
            resp.data["montos_devueltos"],
            {self.producto.producto_id: self.producto.precio},
        )
        self.assertEqual(
            resp.data["productos_devueltos"],
            {self.producto.producto_id: 1},
        )

        resp = client.post(
            f"/api/ventas/{venta_id}/devolver/", payload, format="json"
        )
        self.assertEqual(resp.status_code, 201, resp.data)

        resp = client.get(f"/api/ventas/{venta_id}/")
        self.assertEqual(resp.data["monto_devuelto"], self.producto.precio * 2)
        self.assertEqual(
            resp.data["productos_devueltos"],
            {self.producto.producto_id: 2},
        )

    def test_devolver_seleccion_vacia(self):
        venta_id = self._crear_venta()
        resp = auth_client(self.gerente).post(
            f"/api/ventas/{venta_id}/devolver/",
            {"motivo": "Sin productos", "productos": []},
            format="json",
        )
        self.assertEqual(resp.status_code, 400)

    def _crear_venta_2_productos(self):
        producto2 = Producto.objects.create(
            nombre="Producto D",
            codigo_producto="PD001",
            oem="OEM-D",
            descripcion="Desc D",
            precio_costo=4000,
            stock_minimo=2,
            stock_maximo=50,
            margen_utilidad=Decimal("30.00"),
            proveedor=self.proveedor,
        )
        StockProductoUbicacion.objects.create(
            producto=producto2, ubicacion=self.ubicacion, cantidad=5
        )
        resp = auth_client(self.vendedor).post(
            "/api/ventas/",
            {
                "productos": [
                    {
                        "producto_id": self.producto.producto_id,
                        "cantidad": 1,
                        "precio": self.producto.precio,
                    },
                    {
                        "producto_id": producto2.producto_id,
                        "cantidad": 1,
                        "precio": producto2.precio,
                    },
                ],
                "total": self.producto.precio + producto2.precio,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.data)
        return resp.data["id"], producto2

    def test_anular_error_ubicacion_no_restaura_parcialmente(self):
        venta_id, producto2 = self._crear_venta_2_productos()
        stock1 = StockProductoUbicacion.objects.get(
            producto=self.producto, ubicacion=self.ubicacion
        )
        stock2 = StockProductoUbicacion.objects.get(
            producto=producto2, ubicacion=self.ubicacion
        )
        self.assertEqual(stock1.cantidad, 9)
        self.assertEqual(stock2.cantidad, 4)

        resp = auth_client(self.gerente).post(
            f"/api/ventas/{venta_id}/anular/",
            {
                "motivo": "Error",
                "restauraciones": [
                    {
                        "producto_id": self.producto.producto_id,
                        "ubicacion_id": self.ubicacion.id,
                        "cantidad": 1,
                    },
                    {
                        "producto_id": producto2.producto_id,
                        "ubicacion_id": 999999,
                        "cantidad": 1,
                    },
                ],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 404)
        stock1.refresh_from_db()
        stock2.refresh_from_db()
        self.assertEqual(stock1.cantidad, 9)
        self.assertEqual(stock2.cantidad, 4)
        self.assertFalse(Anulacion.objects.filter(venta_id=venta_id).exists())
        self.assertNotEqual(
            Venta.objects.get(id=venta_id).estado, Venta.Estado.CANCELADA
        )

    def test_devolver_error_tardio_no_parcial(self):
        venta_id, producto2 = self._crear_venta_2_productos()
        stock1 = StockProductoUbicacion.objects.get(
            producto=self.producto, ubicacion=self.ubicacion
        )
        self.assertEqual(stock1.cantidad, 9)

        resp = auth_client(self.gerente).post(
            f"/api/ventas/{venta_id}/devolver/",
            {
                "motivo": "Devolución",
                "productos": [
                    {
                        "producto_id": self.producto.producto_id,
                        "cantidad": 1,
                        "reponer_stock": True,
                        "ubicacion_id": self.ubicacion.id,
                    },
                    {
                        "producto_id": producto2.producto_id,
                        "cantidad": 1,
                        "reponer_stock": True,
                        "ubicacion_id": 999999,
                    },
                ],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 404)
        self.assertFalse(Devolucion.objects.filter(venta_id=venta_id).exists())
        stock1.refresh_from_db()
        self.assertEqual(stock1.cantidad, 9)


class PedidoApiTest(BaseTest):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.producto = Producto.objects.create(
            nombre="Producto D",
            codigo_producto="PD001",
            oem="OEM-D",
            descripcion="Desc D",
            precio_costo=10000,
            stock_minimo=2,
            stock_maximo=50,
            margen_utilidad=Decimal("30.00"),
            proveedor=cls.proveedor,
        )
        StockProductoUbicacion.objects.create(
            producto=cls.producto, ubicacion=cls.ubicacion, cantidad=10
        )

    def _item(self, es_cotizacion=False, **extra):
        payload = {
            "nombre_cliente": "Cliente Uno",
            "telefono_cliente": "912345678",
            "metodo_pago": "EF",
            "es_cotizacion": es_cotizacion,
            "items": [
                {
                    "producto_id": self.producto.producto_id,
                    "codigo_proveedor": self.producto.codigo_producto,
                    "proveedor_id": self.proveedor.proveedor_id,
                    "oem": self.producto.oem,
                    "nombre": self.producto.nombre,
                    "precio_costo": 10000,
                    "porcentaje_utilidad": "30.00",
                    "sumar_envio": True,
                }
            ],
        }
        payload.update(extra)
        return payload

    def test_cotizacion_rut_opcional_busqueda_y_conversion(self):
        client = auth_client(self.vendedor)
        for rut in (None, "", "12.345.678-5", "12345678-5"):
            with self.subTest(rut=rut):
                payload = self._item(es_cotizacion=True)
                if rut is not None:
                    payload["rut_cliente"] = rut
                response = client.post("/api/pedidos/", payload, format="json")
                self.assertEqual(response.status_code, 201, response.data)
                cotizacion = Pedido.objects.get(pk=response.data["id"])
                self.assertEqual(cotizacion.rut_cliente, rut or "")
                self.assertEqual(response.data["rut_cliente"], rut or "")
                detalle = client.get(f"/api/pedidos/{cotizacion.pk}/")
                self.assertEqual(detalle.data["rut_cliente"], rut or "")
                if rut:
                    for termino in ("12.345.678-5", "123456785", "12345678-5", "345678"):
                        historial = client.get("/api/pedidos/", {"search": termino, "estado": "CO"})
                        self.assertIn(cotizacion.pk, [item["id"] for item in historial.data["results"]])
                convertido = client.post(f"/api/pedidos/{cotizacion.pk}/convertir-a-pedido/", {
                    "detalle_ids": list(cotizacion.detalles.values_list("id", flat=True)),
                }, format="json")
                self.assertEqual(convertido.status_code, 201, convertido.data)
                self.assertEqual(convertido.data["rut_cliente"], rut or "")

    def _item_multi(self, n=2):
        payload = self._item()
        item = payload["items"][0]
        payload["items"] = [dict(item) for _ in range(n)]
        return payload

    def _item_producto(self, producto, codigo_proveedor=None, oem=None):
        return {
            "nombre_cliente": "Cliente Uno",
            "telefono_cliente": "912345678",
            "metodo_pago": "EF",
            "items": [
                {
                    "producto_id": producto.producto_id,
                    "codigo_proveedor": codigo_proveedor or producto.codigo_producto,
                    "proveedor_id": self.proveedor.proveedor_id,
                    "oem": oem or producto.oem,
                    "nombre": producto.nombre,
                    "precio_costo": 10000,
                    "porcentaje_utilidad": "30.00",
                    "sumar_envio": True,
                }
            ],
        }

    def _item_custom(self):
        return {
            "nombre_cliente": "Cliente Custom",
            "telefono_cliente": "912345678",
            "metodo_pago": "EF",
            "items": [
                {
                    "producto_id": None,
                    "codigo_proveedor": "CUSTOM-XYZ",
                    "proveedor_id": self.proveedor.proveedor_id,
                    "oem": "CUSTOM-OEM",
                    "nombre": "Repuesto a pedido",
                    "precio_costo": 10000,
                    "porcentaje_utilidad": "30.00",
                    "sumar_envio": True,
                }
            ],
        }

    def test_crear_pedido(self):
        resp = auth_client(self.vendedor).post(
            "/api/pedidos/", self._item(), format="json"
        )
        self.assertEqual(resp.status_code, 201)
        pedido = Pedido.objects.get(id=resp.data["id"])
        self.assertFalse(pedido.es_cotizacion)
        self.assertEqual(pedido.estado, Pedido.Estado.PENDIENTE_RETIRAR)
        self.assertIsNotNone(pedido.venta)
        self.assertEqual(pedido.detalles.count(), 1)
        # El item del pedido de proveedor debe existir para hoy
        dia_hoy = PedidoProveedorDia.objects.filter(fecha=date.today()).first()
        self.assertIsNotNone(dia_hoy)
        self.assertTrue(
            ItemPedidoProveedor.objects.filter(
                dia=dia_hoy, producto=self.producto
            ).exists()
        )

    def test_crear_cotizacion_no_crea_venta(self):
        resp = auth_client(self.vendedor).post(
            "/api/pedidos/", self._item(es_cotizacion=True), format="json"
        )
        self.assertEqual(resp.status_code, 201)
        pedido = Pedido.objects.get(id=resp.data["id"])
        self.assertTrue(pedido.es_cotizacion)
        self.assertIsNone(pedido.venta)

    def test_crear_pedido_con_cantidad(self):
        payload = self._item()
        payload["items"][0]["cantidad"] = 3
        resp = auth_client(self.vendedor).post(
            "/api/pedidos/", payload, format="json"
        )
        self.assertEqual(resp.status_code, 201)
        pedido = Pedido.objects.get(id=resp.data["id"])
        detalle = pedido.detalles.first()
        self.assertEqual(detalle.cantidad, 3)
        self.assertEqual(detalle.precio_final, 60000)
        self.assertEqual(pedido.monto_subtotal, 39000)
        self.assertEqual(pedido.monto_total, 60000)

    def test_stellantis_preserva_descuento_en_pedido_cotizacion_e_historial(self):
        client = auth_client(self.vendedor)
        for es_cotizacion in (True, False):
            for sumar_envio, precio_unitario in ((True, 16900), (False, 12400)):
                with self.subTest(es_cotizacion=es_cotizacion, sumar_envio=sumar_envio):
                    payload = self._item(es_cotizacion=es_cotizacion)
                    item = payload["items"][0]
                    payload["items"].append(dict(item))
                    item.update(cost_modifiers=["stellantis"], cantidad=2, sumar_envio=sumar_envio)
                    response = client.post("/api/pedidos/", payload, format="json")
                    self.assertEqual(response.status_code, 201, response.data)
                    pedido = Pedido.objects.get(pk=response.data["id"])
                    especial = pedido.detalles.get(cost_modifiers=["stellantis"])
                    self.assertEqual(especial.precio_final, precio_unitario * 2)
                    self.assertEqual(pedido.monto_subtotal, 10400 * 2 + 13000)
                    self.assertEqual(pedido.monto_total, precio_unitario * 2 + 20000)
                    historial = client.get(f"/api/pedidos/{pedido.pk}/")
                    for documento in (response.data, historial.data):
                        detalle = next(d for d in documento["detalles"] if d["id"] == especial.pk)
                        self.assertEqual(detalle["cost_modifiers"], ["stellantis"])
                        self.assertEqual(detalle["precio_final"], precio_unitario * 2)
                        self.assertEqual(documento["monto_total"], precio_unitario * 2 + 20000)

    def test_convertir_cotizacion_preserva_descuento_stellantis(self):
        client = auth_client(self.vendedor)
        payload = self._item(es_cotizacion=True)
        payload["items"][0].update(cost_modifiers=["stellantis"], cantidad=2)
        response = client.post("/api/pedidos/", payload, format="json")
        self.assertEqual(response.status_code, 201, response.data)
        detalle = response.data["detalles"][0]
        response = client.post(
            f"/api/pedidos/{response.data['id']}/convertir-a-pedido/",
            {"detalle_ids": [detalle["id"]]}, format="json",
        )
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data["detalles"][0]["cost_modifiers"], ["stellantis"])
        self.assertEqual(response.data["detalles"][0]["precio_final"], 33800)
        self.assertEqual(response.data["monto_total"], 33800)

    def test_marcar_retiro_descuenta_stock_multi_cantidad(self):
        payload = self._item()
        payload["items"][0]["cantidad"] = 4
        resp = auth_client(self.vendedor).post(
            "/api/pedidos/", payload, format="json"
        )
        self.assertEqual(resp.status_code, 201)
        pedido_id = resp.data["id"]
        stock = StockProductoUbicacion.objects.get(
            producto=self.producto, ubicacion=self.ubicacion
        )
        self.assertEqual(stock.cantidad, 10)

        resp = auth_client(self.vendedor).post(
            f"/api/pedidos/{pedido_id}/marcar-retiro/",
            {"persona_retiro": "Juan Perez"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200)
        stock.refresh_from_db()
        self.assertEqual(stock.cantidad, 6)

    def test_devolver_pedido_restaura_stock_multi_cantidad(self):
        payload = self._item()
        payload["items"][0]["cantidad"] = 3
        resp = auth_client(self.vendedor).post(
            "/api/pedidos/", payload, format="json"
        )
        pedido_id = resp.data["id"]
        auth_client(self.vendedor).post(
            f"/api/pedidos/{pedido_id}/cambiar-estado/",
            {"estado": "RE"},
            format="json",
        )
        pedido = Pedido.objects.get(id=pedido_id)
        detalle = PedidoDetalle.objects.get(pedido_id=pedido_id)
        stock = StockProductoUbicacion.objects.get(
            producto=self.producto, ubicacion=self.ubicacion
        )
        self.assertEqual(stock.cantidad, 7)

        resp = auth_client(self.gerente).post(
            f"/api/pedidos/{pedido.id}/devolver/",
            self._devolver_payload(detalle),
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.data)
        devolucion = Devolucion.objects.get(id=resp.data["id"])
        dd = DetalleDevolucion.objects.get(devolucion=devolucion)
        self.assertEqual(dd.cantidad, 3)
        stock.refresh_from_db()
        self.assertEqual(stock.cantidad, 10)

    def test_convertir_cotizacion_preserva_cantidad(self):
        payload = self._item(es_cotizacion=True)
        payload["items"][0]["cantidad"] = 2
        resp = auth_client(self.vendedor).post(
            "/api/pedidos/", payload, format="json"
        )
        cotizacion_id = resp.data["id"]
        detalle = PedidoDetalle.objects.get(pedido_id=cotizacion_id)
        self.assertEqual(detalle.cantidad, 2)
        self.assertEqual(detalle.precio_final, 40000)

        resp = auth_client(self.vendedor).post(
            f"/api/pedidos/{cotizacion_id}/convertir-a-pedido/",
            {"detalle_ids": [detalle.id]},
            format="json",
        )
        self.assertEqual(resp.status_code, 201)
        nuevo_pedido = Pedido.objects.get(id=resp.data["id"])
        nuevo_detalle = nuevo_pedido.detalles.first()
        self.assertEqual(nuevo_detalle.cantidad, 2)
        self.assertEqual(nuevo_detalle.precio_final, 40000)
        self.assertEqual(nuevo_pedido.monto_total, 40000)

    def test_crear_pedido_acepta_todos_los_medios_de_pago_y_documentos(self):
        for metodo_pago in ["EF", "TJ", "TR", "CH"]:
            payload = self._item()
            payload["metodo_pago"] = metodo_pago
            resp = auth_client(self.vendedor).post(
                "/api/pedidos/", payload, format="json"
            )
            self.assertEqual(resp.status_code, 201, f"metodo_pago={metodo_pago}")
            pedido = Pedido.objects.get(id=resp.data["id"])
            self.assertEqual(pedido.metodo_pago, metodo_pago)

        payload = self._item()
        payload["estado_documento"] = "OT"
        resp = auth_client(self.vendedor).post("/api/pedidos/", payload, format="json")
        self.assertEqual(resp.status_code, 201)
        pedido = Pedido.objects.get(id=resp.data["id"])
        self.assertEqual(pedido.estado_documento, Pedido.EstadoDocumento.OTROS)

    def test_cambiar_estado_retira_descuenta_stock(self):
        resp = auth_client(self.vendedor).post(
            "/api/pedidos/", self._item(), format="json"
        )
        pedido_id = resp.data["id"]
        resp = auth_client(self.vendedor).post(
            f"/api/pedidos/{pedido_id}/cambiar-estado/",
            {"estado": "RE"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200)
        pedido = Pedido.objects.get(id=pedido_id)
        self.assertEqual(pedido.estado, Pedido.Estado.RETIRADO)
        self.assertTrue(pedido.stock_descontado)
        stock = StockProductoUbicacion.objects.get(
            producto=self.producto, ubicacion=self.ubicacion
        )
        self.assertEqual(stock.cantidad, 9)

    def test_marcar_retiro(self):
        resp = auth_client(self.vendedor).post(
            "/api/pedidos/", self._item(), format="json"
        )
        pedido_id = resp.data["id"]
        resp = auth_client(self.vendedor).post(
            f"/api/pedidos/{pedido_id}/marcar-retiro/",
            {"persona_retiro": "Maria Lopez"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200)
        pedido = Pedido.objects.get(id=pedido_id)
        self.assertEqual(pedido.estado, Pedido.Estado.RETIRADO)
        self.assertEqual(pedido.persona_retiro, "Maria Lopez")
        self.assertIsNotNone(pedido.fecha_retiro)

    def test_marcar_retiro_dos_veces(self):
        resp = auth_client(self.vendedor).post(
            "/api/pedidos/", self._item(), format="json"
        )
        pedido_id = resp.data["id"]
        client = auth_client(self.vendedor)
        client.post(
            f"/api/pedidos/{pedido_id}/marcar-retiro/",
            {"persona_retiro": "Maria"},
            format="json",
        )
        resp = client.post(
            f"/api/pedidos/{pedido_id}/marcar-retiro/",
            {"persona_retiro": "Maria"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400)

    def test_marcar_retiro_sin_stock_queda_negativo(self):
        producto = Producto.objects.create(
            nombre="Sin Stock", codigo_producto="PSS001", oem="OEM-SS",
            descripcion="Desc", precio_costo=10000, stock_minimo=2,
            stock_maximo=50, margen_utilidad=Decimal("30.00"),
            proveedor=self.proveedor,
        )
        resp = auth_client(self.vendedor).post(
            "/api/pedidos/", self._item_producto(producto), format="json"
        )
        self.assertEqual(resp.status_code, 201)
        pedido_id = resp.data["id"]
        resp = auth_client(self.vendedor).post(
            f"/api/pedidos/{pedido_id}/marcar-retiro/",
            {"persona_retiro": "Maria Lopez"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200)
        pedido = Pedido.objects.get(id=pedido_id)
        self.assertTrue(pedido.stock_descontado)
        total = sum(
            s.cantidad
            for s in StockProductoUbicacion.objects.filter(producto=producto)
        )
        self.assertEqual(total, -1)

    def test_crear_pedido_resuelve_producto_por_codigo(self):
        a = Producto.objects.create(
            nombre="Copiado", codigo_producto="9816338580", oem="OEM-A",
            descripcion="Desc", precio_costo=10000, stock_minimo=2,
            stock_maximo=50, margen_utilidad=Decimal("30.00"),
            proveedor=self.proveedor,
        )
        b = Producto.objects.create(
            nombre="Real", codigo_producto="1806A-05", oem="OEM-B",
            descripcion="Desc", precio_costo=10000, stock_minimo=2,
            stock_maximo=50, margen_utilidad=Decimal("30.00"),
            proveedor=self.proveedor,
        )
        resp = auth_client(self.vendedor).post(
            "/api/pedidos/",
            self._item_producto(a, codigo_proveedor="1806A-05"),
            format="json",
        )
        self.assertEqual(resp.status_code, 201)
        detalle = PedidoDetalle.objects.get(pedido_id=resp.data["id"])
        self.assertEqual(detalle.producto_id, b.producto_id)
        dia = PedidoProveedorDia.objects.filter(fecha=date.today()).first()
        self.assertTrue(
            ItemPedidoProveedor.objects.filter(dia=dia, producto=b).exists()
        )
        self.assertFalse(
            ItemPedidoProveedor.objects.filter(dia=dia, producto=a).exists()
        )

    def test_retiro_fk_incoherente_descuenta_producto_correcto(self):
        a = Producto.objects.create(
            nombre="Copiado", codigo_producto="9816338580", oem="OEM-A",
            descripcion="Desc", precio_costo=10000, stock_minimo=2,
            stock_maximo=50, margen_utilidad=Decimal("30.00"),
            proveedor=self.proveedor,
        )
        b = Producto.objects.create(
            nombre="Real", codigo_producto="1806A-05", oem="OEM-B",
            descripcion="Desc", precio_costo=10000, stock_minimo=2,
            stock_maximo=50, margen_utilidad=Decimal("30.00"),
            proveedor=self.proveedor,
        )
        StockProductoUbicacion.objects.create(
            producto=a, ubicacion=self.ubicacion, cantidad=5
        )
        StockProductoUbicacion.objects.create(
            producto=b, ubicacion=self.ubicacion, cantidad=5
        )
        venta = Venta.objects.create(
            usuario=self.vendedor, monto_total=10000, monto_subtotal=10000,
            estado=Venta.Estado.COMPLETADA, tipo_documento=Venta.TipoDocumento.PEDIDO,
        )
        pedido = Pedido.objects.create(
            usuario=self.vendedor, nombre_cliente="Cliente X",
            telefono_cliente="1", monto_subtotal=10000, monto_total=10000,
            estado=Pedido.Estado.PENDIENTE_RETIRAR, venta=venta,
        )
        PedidoDetalle.objects.create(
            pedido=pedido, producto=a, codigo_proveedor="1806A-05",
            proveedor=self.proveedor, oem="OEM-B", nombre="Real",
            precio_costo=10000, porcentaje_utilidad=Decimal("30.00"),
            precio_final=20000,
        )
        resp = auth_client(self.vendedor).post(
            f"/api/pedidos/{pedido.id}/marcar-retiro/",
            {"persona_retiro": "Maria"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200)
        detalle = PedidoDetalle.objects.get(pedido_id=pedido.id)
        self.assertEqual(detalle.producto_id, b.producto_id)
        self.assertEqual(
            StockProductoUbicacion.objects.get(
                producto=a, ubicacion=self.ubicacion
            ).cantidad,
            5,
        )
        self.assertEqual(
            StockProductoUbicacion.objects.get(
                producto=b, ubicacion=self.ubicacion
            ).cantidad,
            4,
        )

    def test_retiro_item_custom_no_crea_stock(self):
        resp = auth_client(self.vendedor).post(
            "/api/pedidos/", self._item_custom(), format="json"
        )
        self.assertEqual(resp.status_code, 201)
        pedido_id = resp.data["id"]
        stock_before = StockProductoUbicacion.objects.count()
        resp = auth_client(self.vendedor).post(
            f"/api/pedidos/{pedido_id}/marcar-retiro/",
            {"persona_retiro": "Maria"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200)
        pedido = Pedido.objects.get(id=pedido_id)
        self.assertTrue(pedido.stock_descontado)
        self.assertEqual(StockProductoUbicacion.objects.count(), stock_before)

    def test_cancelar_pedido(self):
        resp = auth_client(self.vendedor).post(
            "/api/pedidos/", self._item(), format="json"
        )
        pedido_id = resp.data["id"]
        resp = auth_client(self.vendedor).post(
            f"/api/pedidos/{pedido_id}/cancelar/",
            {"motivo": "Cliente no lo retiró"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200)
        pedido = Pedido.objects.get(id=pedido_id)
        self.assertEqual(pedido.estado, Pedido.Estado.CANCELADO)
        self.assertEqual(pedido.motivo_cancelacion, "Cliente no lo retiró")

    def test_convertir_cotizacion_a_pedido(self):
        resp = auth_client(self.vendedor).post(
            "/api/pedidos/", self._item(es_cotizacion=True), format="json"
        )
        cotizacion_id = resp.data["id"]
        detalle_id = PedidoDetalle.objects.get(pedido_id=cotizacion_id).id

        resp = auth_client(self.vendedor).post(
            f"/api/pedidos/{cotizacion_id}/convertir-a-pedido/",
            {"detalle_ids": [detalle_id], "nombre_cliente": "Cliente Convertido"},
            format="json",
        )
        self.assertEqual(resp.status_code, 201)
        nuevo = Pedido.objects.get(id=resp.data["id"])
        self.assertFalse(nuevo.es_cotizacion)
        self.assertIsNotNone(nuevo.venta)

    def test_convertir_cotizacion_dos_veces(self):
        resp = auth_client(self.vendedor).post(
            "/api/pedidos/", self._item(es_cotizacion=True), format="json"
        )
        cotizacion_id = resp.data["id"]
        detalle_id = PedidoDetalle.objects.get(pedido_id=cotizacion_id).id
        client = auth_client(self.vendedor)
        payload = {"detalle_ids": [detalle_id]}
        client.post(
            f"/api/pedidos/{cotizacion_id}/convertir-a-pedido/",
            payload,
            format="json",
        )
        resp = client.post(
            f"/api/pedidos/{cotizacion_id}/convertir-a-pedido/",
            payload,
            format="json",
        )
        self.assertEqual(resp.status_code, 400)

    def _crear_pedido_retirado(self):
        resp = auth_client(self.vendedor).post(
            "/api/pedidos/", self._item(), format="json"
        )
        pedido_id = resp.data["id"]
        auth_client(self.vendedor).post(
            f"/api/pedidos/{pedido_id}/cambiar-estado/",
            {"estado": "RE"},
            format="json",
        )
        pedido = Pedido.objects.get(id=pedido_id)
        detalle = PedidoDetalle.objects.get(pedido_id=pedido_id)
        return pedido, detalle

    def _devolver_payload(self, detalle, monto=None, reponer=True):
        return {
            "motivo": "Cliente devolvió el pedido",
            "productos": [
                {
                    "pedido_detalle_id": detalle.id,
                    "monto_devuelto": monto if monto is not None else detalle.precio_final,
                    "reponer_stock": reponer,
                    "ubicacion_id": self.ubicacion.id if reponer else None,
                }
            ],
        }

    def test_devolver_pedido_retirado(self):
        pedido, detalle = self._crear_pedido_retirado()
        self.assertEqual(pedido.stock_descontado, True)
        stock = StockProductoUbicacion.objects.get(
            producto=self.producto, ubicacion=self.ubicacion
        )
        self.assertEqual(stock.cantidad, 9)

        resp = auth_client(self.gerente).post(
            f"/api/pedidos/{pedido.id}/devolver/",
            self._devolver_payload(detalle),
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.data)

        devolucion = Devolucion.objects.get(id=resp.data["id"])
        self.assertEqual(devolucion.monto_devuelto, detalle.precio_final)
        self.assertEqual(devolucion.venta_id, pedido.venta_id)
        self.assertEqual(resp.data["pedido_id"], pedido.id)

        pedido.refresh_from_db()
        self.assertEqual(pedido.estado, Pedido.Estado.DEVUELTO)
        self.assertTrue(pedido.activo)
        self.assertEqual(pedido.venta.estado, Venta.Estado.COMPLETADA)

        dd = DetalleDevolucion.objects.get(devolucion=devolucion)
        self.assertEqual(dd.pedido_detalle_id, detalle.id)
        self.assertEqual(dd.cantidad, 1)
        self.assertEqual(dd.precio_unitario, detalle.precio_final)
        self.assertEqual(dd.producto_id, self.producto.producto_id)

        stock.refresh_from_db()
        self.assertEqual(stock.cantidad, 10)

    def test_devolver_pedido_pendiente_no_restaura_stock(self):
        resp = auth_client(self.vendedor).post(
            "/api/pedidos/", self._item(), format="json"
        )
        pedido = Pedido.objects.get(id=resp.data["id"])
        self.assertFalse(pedido.stock_descontado)
        detalle = PedidoDetalle.objects.get(pedido_id=pedido.id)

        resp = auth_client(self.gerente).post(
            f"/api/pedidos/{pedido.id}/devolver/",
            self._devolver_payload(detalle),
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.data)

        pedido.refresh_from_db()
        self.assertEqual(pedido.estado, Pedido.Estado.DEVUELTO)
        stock = StockProductoUbicacion.objects.get(
            producto=self.producto, ubicacion=self.ubicacion
        )
        self.assertEqual(stock.cantidad, 10)

    def test_devolver_pedido_linea_custom(self):
        resp = auth_client(self.vendedor).post(
            "/api/pedidos/",
            {
                "nombre_cliente": "Cliente Custom",
                "telefono_cliente": "912345678",
                "metodo_pago": "EF",
                "items": [
                    {
                        "producto_id": None,
                        "codigo_proveedor": "CUST1",
                        "proveedor_id": self.proveedor.proveedor_id,
                        "oem": "OEM-CUSTOM",
                        "nombre": "Pieza Especial",
                        "precio_costo": 20000,
                        "porcentaje_utilidad": "30.00",
                        "sumar_envio": True,
                    }
                ],
            },
            format="json",
        )
        pedido = Pedido.objects.get(id=resp.data["id"])
        detalle = PedidoDetalle.objects.get(pedido_id=pedido.id)
        self.assertIsNone(detalle.producto)

        resp = auth_client(self.gerente).post(
            f"/api/pedidos/{pedido.id}/devolver/",
            self._devolver_payload(detalle),
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.data)
        devolucion = Devolucion.objects.get(id=resp.data["id"])
        dd = DetalleDevolucion.objects.get(devolucion=devolucion)
        self.assertIsNone(dd.producto)
        self.assertEqual(dd.nombre, "Pieza Especial")
        self.assertEqual(dd.precio_unitario, detalle.precio_final)

    def test_devolver_pedido_monto_editado(self):
        pedido, detalle = self._crear_pedido_retirado()
        monto = detalle.precio_final - 2000
        resp = auth_client(self.gerente).post(
            f"/api/pedidos/{pedido.id}/devolver/",
            self._devolver_payload(detalle, monto=monto),
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.data)
        devolucion = Devolucion.objects.get(id=resp.data["id"])
        self.assertEqual(devolucion.monto_devuelto, monto)

    def test_devolver_pedido_excede_precio(self):
        pedido, detalle = self._crear_pedido_retirado()
        resp = auth_client(self.gerente).post(
            f"/api/pedidos/{pedido.id}/devolver/",
            self._devolver_payload(detalle, monto=detalle.precio_final + 1000),
            format="json",
        )
        self.assertEqual(resp.status_code, 400)

    def test_devolver_pedido_doble(self):
        pedido, detalle = self._crear_pedido_retirado()
        client = auth_client(self.gerente)
        resp = client.post(
            f"/api/pedidos/{pedido.id}/devolver/",
            self._devolver_payload(detalle),
            format="json",
        )
        self.assertEqual(resp.status_code, 201)
        resp = client.post(
            f"/api/pedidos/{pedido.id}/devolver/",
            self._devolver_payload(detalle),
            format="json",
        )
        self.assertEqual(resp.status_code, 400)

    def test_devolver_pedido_parcial_dos_veces(self):
        resp = auth_client(self.vendedor).post(
            "/api/pedidos/", self._item_multi(2), format="json"
        )
        pedido = Pedido.objects.get(id=resp.data["id"])
        auth_client(self.vendedor).post(
            f"/api/pedidos/{pedido.id}/cambiar-estado/",
            {"estado": "RE"},
            format="json",
        )
        detalles = list(PedidoDetalle.objects.filter(pedido_id=pedido.id).order_by("id"))
        self.assertEqual(len(detalles), 2)
        stock = StockProductoUbicacion.objects.get(
            producto=self.producto, ubicacion=self.ubicacion
        )
        self.assertEqual(stock.cantidad, 8)

        client = auth_client(self.gerente)

        resp = client.post(
            f"/api/pedidos/{pedido.id}/devolver/",
            self._devolver_payload(detalles[0]),
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.data)

        pedido.refresh_from_db()
        self.assertEqual(pedido.estado, Pedido.Estado.RETIRADO)
        stock.refresh_from_db()
        self.assertEqual(stock.cantidad, 9)

        resp = client.get(f"/api/pedidos/{pedido.id}/")
        self.assertTrue(resp.data["devuelto_parcial"])
        self.assertEqual(resp.data["lineas_devueltas"], 1)
        self.assertEqual(resp.data["lineas_total"], 2)
        self.assertEqual(resp.data["monto_devuelto"], detalles[0].precio_final)
        detalle_data = next(
            d for d in resp.data["detalles"] if d["id"] == detalles[0].id
        )
        self.assertTrue(detalle_data["devuelto"])
        self.assertEqual(detalle_data["monto_devuelto"], detalles[0].precio_final)

        resp = client.post(
            f"/api/pedidos/{pedido.id}/devolver/",
            self._devolver_payload(detalles[1]),
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.data)

        pedido.refresh_from_db()
        self.assertEqual(pedido.estado, Pedido.Estado.DEVUELTO)
        stock.refresh_from_db()
        self.assertEqual(stock.cantidad, 10)

        resp = client.get(f"/api/pedidos/{pedido.id}/")
        self.assertFalse(resp.data["devuelto_parcial"])
        self.assertEqual(resp.data["lineas_devueltas"], 2)
        self.assertEqual(
            resp.data["monto_devuelto"],
            detalles[0].precio_final + detalles[1].precio_final,
        )

    def test_devolver_pedido_parcial_pendiente(self):
        resp = auth_client(self.vendedor).post(
            "/api/pedidos/", self._item_multi(2), format="json"
        )
        pedido = Pedido.objects.get(id=resp.data["id"])
        detalle = PedidoDetalle.objects.filter(pedido_id=pedido.id).order_by("id").first()

        resp = auth_client(self.gerente).post(
            f"/api/pedidos/{pedido.id}/devolver/",
            self._devolver_payload(detalle),
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.data)

        pedido.refresh_from_db()
        self.assertEqual(pedido.estado, Pedido.Estado.PENDIENTE_RETIRAR)

        resp = auth_client(self.gerente).get(f"/api/pedidos/{pedido.id}/")
        self.assertTrue(resp.data["devuelto_parcial"])
        self.assertEqual(resp.data["lineas_devueltas"], 1)

    def test_devolver_pedido_seleccion_vacia(self):
        resp = auth_client(self.vendedor).post(
            "/api/pedidos/", self._item(), format="json"
        )
        pedido_id = resp.data["id"]
        resp = auth_client(self.gerente).post(
            f"/api/pedidos/{pedido_id}/devolver/",
            {"motivo": "Sin líneas", "productos": []},
            format="json",
        )
        self.assertEqual(resp.status_code, 400)

    def test_devolver_pedido_reponer_requiere_ubicacion(self):
        pedido, detalle = self._crear_pedido_retirado()
        payload = self._devolver_payload(detalle)
        payload["productos"][0]["ubicacion_id"] = None
        resp = auth_client(self.gerente).post(
            f"/api/pedidos/{pedido.id}/devolver/",
            payload,
            format="json",
        )
        self.assertEqual(resp.status_code, 400)

    def test_devolver_pedido_vendedor_denegado(self):
        pedido, detalle = self._crear_pedido_retirado()
        resp = auth_client(self.vendedor).post(
            f"/api/pedidos/{pedido.id}/devolver/",
            self._devolver_payload(detalle),
            format="json",
        )
        self.assertEqual(resp.status_code, 403)

    def test_devolver_cotizacion_denegado(self):
        resp = auth_client(self.vendedor).post(
            "/api/pedidos/", self._item(es_cotizacion=True), format="json"
        )
        cotizacion_id = resp.data["id"]
        resp = auth_client(self.gerente).post(
            f"/api/pedidos/{cotizacion_id}/devolver/",
            {"motivo": "N/A", "productos": []},
            format="json",
        )
        self.assertEqual(resp.status_code, 400)

    def test_dashboard_resta_devolucion_pedido(self):
        pedido, detalle = self._crear_pedido_retirado()
        auth_client(self.gerente).post(
            f"/api/pedidos/{pedido.id}/devolver/",
            self._devolver_payload(detalle),
            format="json",
        )
        resp = auth_client(self.gerente).get("/api/dashboard/stats/")
        self.assertEqual(resp.data["ventas_dia"]["devoluciones"], detalle.precio_final)
        self.assertEqual(
            resp.data["ventas_dia"]["total"],
            pedido.venta.monto_total - detalle.precio_final,
        )

    def test_crear_pedido_pago_mixto_total_valido_e_invalido(self):
        client = auth_client(self.vendedor)
        # Item default: precio_costo=10000, utilidad=30 -> base=13000 -> con IVA=15470 + 4500=19970 -> round=20000
        bad_payload = self._item(
            pagos=[
                {"metodo_pago": "EF", "monto": 10000},
                {"metodo_pago": "TJ", "monto": 5000},
            ],
            es_abono=False,
        )
        resp = client.post("/api/pedidos/", bad_payload, format="json")
        self.assertEqual(resp.status_code, 400)
        self.assertIn("pagos", resp.data)

        ok_payload = self._item(
            pagos=[
                {"metodo_pago": "EF", "monto": 12000},
                {"metodo_pago": "TJ", "monto": 8000},
            ],
            es_abono=False,
        )
        resp = client.post("/api/pedidos/", ok_payload, format="json")
        self.assertEqual(resp.status_code, 201, resp.data)
        self.assertEqual(resp.data["monto_total"], 20000)
        self.assertEqual(resp.data["monto_pagado"], 20000)
        self.assertEqual(resp.data["saldo_pendiente"], 0)
        self.assertEqual(len(resp.data["pagos"]), 2)

    def test_crear_pedido_abono_parcial_y_conciliacion_al_retirar(self):
        client = auth_client(self.vendedor)
        # Abono >= total debe fallar
        resp_exceso = client.post(
            "/api/pedidos/",
            self._item(pagos=[{"metodo_pago": "EF", "monto": 20000}], es_abono=True),
            format="json",
        )
        self.assertEqual(resp_exceso.status_code, 400)

        # Abono parcial de $7000 sobre $20000
        resp = client.post(
            "/api/pedidos/",
            self._item(pagos=[{"metodo_pago": "EF", "monto": 7000}], es_abono=True),
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.data)
        pedido_id = resp.data["id"]
        self.assertTrue(resp.data["es_abono"])
        self.assertEqual(resp.data["monto_pagado"], 7000)
        self.assertEqual(resp.data["saldo_pendiente"], 13000)

        # Intentar cambiar estado a RE sin conciliar debe fallar
        resp_cambio = client.post(
            f"/api/pedidos/{pedido_id}/cambiar-estado/",
            {"estado": "RE"},
            format="json",
        )
        self.assertEqual(resp_cambio.status_code, 400)

        # Intentar marcar retiro sin pagos o con monto distinto al saldo pendiente debe fallar
        resp_retiro_sin_pago = client.post(
            f"/api/pedidos/{pedido_id}/marcar-retiro/",
            {"persona_retiro": "Juan Perez"},
            format="json",
        )
        self.assertEqual(resp_retiro_sin_pago.status_code, 400)

        resp_retiro_incompleto = client.post(
            f"/api/pedidos/{pedido_id}/marcar-retiro/",
            {
                "persona_retiro": "Juan Perez",
                "pagos": [{"metodo_pago": "TJ", "monto": 5000}],
            },
            format="json",
        )
        self.assertEqual(resp_retiro_incompleto.status_code, 400)

        # Retirar conciliando el saldo pendiente ($13000) con pago mixto
        resp_retiro_ok = client.post(
            f"/api/pedidos/{pedido_id}/marcar-retiro/",
            {
                "persona_retiro": "Juan Perez",
                "pagos": [
                    {"metodo_pago": "TJ", "monto": 10000},
                    {"metodo_pago": "TR", "monto": 3000},
                ],
            },
            format="json",
        )
        self.assertEqual(resp_retiro_ok.status_code, 200, resp_retiro_ok.data)
        self.assertEqual(resp_retiro_ok.data["estado"], Pedido.Estado.RETIRADO)
        self.assertEqual(resp_retiro_ok.data["monto_pagado"], 20000)
        self.assertEqual(resp_retiro_ok.data["saldo_pendiente"], 0)
        self.assertEqual(len(resp_retiro_ok.data["pagos"]), 3)

    def test_crear_pedido_abono_cero_y_retiro_pago_mixto(self):
        client = auth_client(self.vendedor)
        resp = client.post(
            "/api/pedidos/",
            self._item(pagos=[], es_abono=True),
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.data)
        pedido_id = resp.data["id"]
        self.assertEqual(resp.data["monto_pagado"], 0)
        self.assertEqual(resp.data["saldo_pendiente"], 20000)
        self.assertEqual(resp.data["pagos"], [])

        # Devolver sin pagos registrados debe fallar
        detalle = PedidoDetalle.objects.get(pedido_id=pedido_id)
        resp_dev = auth_client(self.gerente).post(
            f"/api/pedidos/{pedido_id}/devolver/",
            self._devolver_payload(detalle, monto=1000),
            format="json",
        )
        self.assertEqual(resp_dev.status_code, 400)

        # Retirar pagando el 100% al retiro
        resp_ret = client.post(
            f"/api/pedidos/{pedido_id}/marcar-retiro/",
            {
                "persona_retiro": "Cliente Cero",
                "pagos": [{"metodo_pago": "TR", "monto": 20000}],
            },
            format="json",
        )
        self.assertEqual(resp_ret.status_code, 200, resp_ret.data)
        self.assertEqual(resp_ret.data["monto_pagado"], 20000)
        self.assertEqual(resp_ret.data["saldo_pendiente"], 0)

    def test_devolver_pedido_limitado_a_monto_pagado(self):
        client = auth_client(self.vendedor)
        resp = client.post(
            "/api/pedidos/",
            self._item(pagos=[{"metodo_pago": "EF", "monto": 6000}], es_abono=True),
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.data)
        pedido_id = resp.data["id"]
        detalle = PedidoDetalle.objects.get(pedido_id=pedido_id)

        # Intentar devolver $20000 cuando solo pagó $6000 debe fallar
        resp_exceso = auth_client(self.gerente).post(
            f"/api/pedidos/{pedido_id}/devolver/",
            self._devolver_payload(detalle, monto=20000),
            format="json",
        )
        self.assertEqual(resp_exceso.status_code, 400)

        # Devolver hasta $6000 funciona
        resp_ok = auth_client(self.gerente).post(
            f"/api/pedidos/{pedido_id}/devolver/",
            self._devolver_payload(detalle, monto=6000),
            format="json",
        )
        self.assertEqual(resp_ok.status_code, 201, resp_ok.data)
        self.assertEqual(resp_ok.data["monto_devuelto"], 6000)

    def test_convertir_cotizacion_con_abono_y_retiro(self):
        client = auth_client(self.vendedor)
        resp_cot = client.post(
            "/api/pedidos/",
            self._item(es_cotizacion=True),
            format="json",
        )
        self.assertEqual(resp_cot.status_code, 201)
        cot_id = resp_cot.data["id"]
        det_id = resp_cot.data["detalles"][0]["id"]

        resp_conv = client.post(
            f"/api/pedidos/{cot_id}/convertir-a-pedido/",
            {
                "detalle_ids": [det_id],
                "pagos": [{"metodo_pago": "EF", "monto": 5000}],
                "es_abono": True,
            },
            format="json",
        )
        self.assertEqual(resp_conv.status_code, 201, resp_conv.data)
        self.assertEqual(resp_conv.data["monto_pagado"], 5000)
        self.assertEqual(resp_conv.data["saldo_pendiente"], 15000)


class PedidoProveedorTest(BaseTest):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.producto = Producto.objects.create(
            nombre="Producto E",
            codigo_producto="PE001",
            oem="OEM-E",
            descripcion="Desc E",
            precio_costo=5000,
            stock_minimo=2,
            stock_maximo=50,
            margen_utilidad=Decimal("30.00"),
            proveedor=cls.proveedor,
        )

    def test_hoy_crea_dia(self):
        resp = auth_client(self.gerente).get("/api/pedidos-proveedor/hoy/")
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(PedidoProveedorDia.objects.filter(fecha=date.today()).exists())

    def test_agregar_item_producto(self):
        client = auth_client(self.gerente)
        client.get("/api/pedidos-proveedor/hoy/")
        resp = client.post(
            "/api/pedidos-proveedor/agregar-item/",
            {"producto_id": self.producto.producto_id},
            format="json",
        )
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.data["created"])
        dia = PedidoProveedorDia.objects.get(fecha=date.today())
        self.assertTrue(
            ItemPedidoProveedor.objects.filter(
                dia=dia, producto=self.producto
            ).exists()
        )

    def test_agregar_item_custom(self):
        client = auth_client(self.gerente)
        client.get("/api/pedidos-proveedor/hoy/")
        resp = client.post(
            "/api/pedidos-proveedor/agregar-item/",
            {
                "proveedor_id": self.proveedor.proveedor_id,
                "nombre_custom": "Item Especial",
                "codigo_proveedor_custom": "XYZ",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 200)
        dia = PedidoProveedorDia.objects.get(fecha=date.today())
        item = ItemPedidoProveedor.objects.get(dia=dia, nombre_custom="Item Especial")
        self.assertIsNone(item.producto)

    def test_toggle_y_eliminar_item(self):
        client = auth_client(self.gerente)
        client.get("/api/pedidos-proveedor/hoy/")
        client.post(
            "/api/pedidos-proveedor/agregar-item/",
            {"producto_id": self.producto.producto_id},
            format="json",
        )
        dia = PedidoProveedorDia.objects.get(fecha=date.today())
        item = dia.items.get(producto=self.producto)

        resp = client.post(
            f"/api/pedidos-proveedor/{dia.id}/toggle-item/{item.id}/"
        )
        self.assertEqual(resp.status_code, 200)
        item.refresh_from_db()
        self.assertTrue(item.pedido)

        resp = client.delete(
            f"/api/pedidos-proveedor/{dia.id}/eliminar-item/{item.id}/"
        )
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(ItemPedidoProveedor.objects.filter(id=item.id).exists())

    def test_finalizar_transfiere_pendientes(self):
        client = auth_client(self.gerente)
        client.get("/api/pedidos-proveedor/hoy/")
        client.post(
            "/api/pedidos-proveedor/agregar-item/",
            {"producto_id": self.producto.producto_id},
            format="json",
        )
        dia = PedidoProveedorDia.objects.get(fecha=date.today())
        resp = client.post(f"/api/pedidos-proveedor/{dia.id}/finalizar/")
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.data["finalizado"])
        dia.refresh_from_db()
        self.assertTrue(dia.finalizado)
        dia_manana = PedidoProveedorDia.objects.get(
            fecha=date.today() + timedelta(days=1)
        )
        self.assertTrue(
            ItemPedidoProveedor.objects.filter(
                dia=dia_manana, producto=self.producto
            ).exists()
        )

    def test_transferir(self):
        client = auth_client(self.gerente)
        client.get("/api/pedidos-proveedor/hoy/")
        client.post(
            "/api/pedidos-proveedor/agregar-item/",
            {"producto_id": self.producto.producto_id},
            format="json",
        )
        dia = PedidoProveedorDia.objects.get(fecha=date.today())
        resp = client.post(f"/api/pedidos-proveedor/{dia.id}/transferir/")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["transferidos"], 1)


class ProductoActionsTest(BaseTest):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.producto = Producto.objects.create(
            nombre="Producto F",
            codigo_producto="PF001",
            oem="OEM-F",
            descripcion="Desc F",
            precio_costo=5000,
            stock_minimo=2,
            stock_maximo=50,
            margen_utilidad=Decimal("30.00"),
            proveedor=cls.proveedor,
        )
        StockProductoUbicacion.objects.create(
            producto=cls.producto, ubicacion=cls.ubicacion, cantidad=5
        )

    def test_por_codigo(self):
        resp = auth_client(self.vendedor).get(
            "/api/productos/por-codigo/?codigo=PF001"
        )
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.data["encontrado"])
        self.assertEqual(resp.data["producto"]["codigo_producto"], "PF001")

    def test_por_codigo_no_encontrado(self):
        resp = auth_client(self.vendedor).get(
            "/api/productos/por-codigo/?codigo=NOPE"
        )
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(resp.data["encontrado"])

    def test_ajustar_stock(self):
        resp = auth_client(self.bodeguero).post(
            f"/api/productos/{self.producto.producto_id}/ajustar-stock/",
            {
                "ajustes": [{"ubicacion_id": self.ubicacion.id, "cantidad": 15}],
                "motivo": "Conteo físico",
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 200)
        stock = StockProductoUbicacion.objects.get(
            producto=self.producto, ubicacion=self.ubicacion
        )
        self.assertEqual(stock.cantidad, 15)
        self.assertTrue(
            AjusteStock.objects.filter(producto=self.producto, motivo="Conteo físico").exists()
        )

    def test_historial_ajustes(self):
        AjusteStock.objects.create(
            producto=self.producto,
            ubicacion=self.ubicacion,
            usuario=self.bodeguero,
            cantidad_anterior=5,
            cantidad_nueva=8,
            motivo="Ajuste",
        )
        resp = auth_client(self.bodeguero).get(
            f"/api/productos/{self.producto.producto_id}/historial-ajustes/"
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(resp.data), 1)

    def test_ignorar_stock_permanente(self):
        resp = auth_client(self.gerente).post(
            f"/api/productos/{self.producto.producto_id}/ignorar-stock/",
            {"accion": "ignorar_permanente"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200)
        self.producto.refresh_from_db()
        self.assertTrue(self.producto.ignorar_stock_permanente)

    def test_ignorar_stock_invalido(self):
        resp = auth_client(self.gerente).post(
            f"/api/productos/{self.producto.producto_id}/ignorar-stock/",
            {"accion": "algo_mas"},
            format="json",
        )
        self.assertEqual(resp.status_code, 400)

    def test_historial_precios(self):
        PrecioHistorico.objects.create(
            producto=self.producto,
            precio_costo_anterior=5000,
            precio_costo_nuevo=6000,
            precio_venta_anterior=10000,
            precio_venta_nuevo=11000,
        )
        resp = auth_client(self.gerente).get(
            f"/api/productos/{self.producto.producto_id}/historial-precios/"
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["count"], 1)

    def test_ultima_factura_none(self):
        resp = auth_client(self.vendedor).get(
            f"/api/productos/{self.producto.producto_id}/ultima-factura/"
        )
        self.assertEqual(resp.status_code, 200)
        self.assertIsNone(resp.data)


class RolePermissionTest(BaseTest):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()

    def test_vendedor_no_crea_producto(self):
        resp = auth_client(self.vendedor).post(
            "/api/productos/",
            {
                "nombre": "Nuevo",
                "codigo_producto": "NUEVO1",
                "oem": "OEM",
                "descripcion": "Desc",
                "precio_costo": 1000,
                "margen_utilidad": "30.00",
                "stock_minimo": 1,
                "stock_maximo": 10,
                "proveedor": self.proveedor.proveedor_id,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 403)

    def test_vendedor_no_crea_proveedor(self):
        resp = auth_client(self.vendedor).post(
            "/api/proveedores/",
            {"tax_id": "1234567-4", "nombre": "Prov"},
            format="json",
        )
        self.assertEqual(resp.status_code, 403)

    def test_gerente_crea_producto(self):
        resp = auth_client(self.gerente).post(
            "/api/productos/",
            {
                "nombre": "Nuevo",
                "codigo_producto": "NUEVO2",
                "oem": "OEM",
                "descripcion": "Desc",
                "precio_costo": 1000,
                "margen_utilidad": "30.00",
                "stock_minimo": 1,
                "stock_maximo": 10,
                "proveedor": self.proveedor.proveedor_id,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201)

    def test_bodeguero_puede_listar_productos(self):
        resp = auth_client(self.bodeguero).get("/api/productos/")
        self.assertEqual(resp.status_code, 200)

    def test_vendedor_puede_crear_venta(self):
        producto = Producto.objects.create(
            nombre="Producto G",
            codigo_producto="PG001",
            oem="OEM-G",
            descripcion="Desc G",
            precio_costo=5000,
            stock_minimo=1,
            stock_maximo=10,
            margen_utilidad=Decimal("30.00"),
            proveedor=self.proveedor,
        )
        StockProductoUbicacion.objects.create(
            producto=producto, ubicacion=self.ubicacion, cantidad=5
        )
        resp = auth_client(self.vendedor).post(
            "/api/ventas/",
            {
                "productos": [
                    {
                        "producto_id": producto.producto_id,
                        "cantidad": 1,
                        "precio": producto.precio,
                    }
                ],
                "total": producto.precio,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201)


class DashboardTest(BaseTest):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.producto = Producto.objects.create(
            nombre="Producto H",
            codigo_producto="PH001",
            oem="OEM-H",
            descripcion="Desc H",
            precio_costo=5000,
            stock_minimo=5,
            stock_maximo=50,
            margen_utilidad=Decimal("30.00"),
            proveedor=cls.proveedor,
        )
        # Bajo mínimo: 2 < 5
        StockProductoUbicacion.objects.create(
            producto=cls.producto, ubicacion=cls.ubicacion, cantidad=2
        )

    def _crear_venta(self, monto=15000, usuario=None):
        usuario = usuario or self.vendedor
        Venta.objects.create(
            usuario=usuario,
            monto_total=monto,
            monto_subtotal=monto,
            estado=Venta.Estado.COMPLETADA,
        )

    def test_dashboard_gerente_agrega_todos(self):
        self._crear_venta(monto=10000, usuario=self.vendedor)
        self._crear_venta(monto=20000, usuario=self.vendedor2)
        resp = auth_client(self.gerente).get("/api/dashboard/stats/")
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.data["es_gerente"])
        self.assertEqual(resp.data["ventas_dia"]["total"], 30000)
        self.assertEqual(resp.data["ventas_dia"]["cantidad"], 2)

    def test_dashboard_vendedor_solo_propias(self):
        self._crear_venta(monto=10000, usuario=self.vendedor)
        self._crear_venta(monto=20000, usuario=self.vendedor2)
        resp = auth_client(self.vendedor).get("/api/dashboard/stats/")
        self.assertFalse(resp.data["es_gerente"])
        self.assertEqual(resp.data["ventas_dia"]["total"], 10000)

    def test_dashboard_resta_devoluciones(self):
        venta = Venta.objects.create(
            usuario=self.vendedor,
            monto_total=15000,
            monto_subtotal=15000,
            estado=Venta.Estado.COMPLETADA,
        )
        Devolucion.objects.create(
            venta=venta,
            usuario=self.vendedor,
            motivo="Dev",
            monto_devuelto=3000,
        )
        resp = auth_client(self.gerente).get("/api/dashboard/stats/")
        self.assertEqual(resp.data["ventas_dia"]["total"], 12000)
        self.assertEqual(resp.data["ventas_dia"]["devoluciones"], 3000)

    def test_dashboard_anulacion_no_aparece(self):
        venta = Venta.objects.create(
            usuario=self.vendedor,
            monto_total=9000,
            monto_subtotal=9000,
            estado=Venta.Estado.COMPLETADA,
        )
        Anulacion.objects.create(venta=venta, usuario=self.vendedor, motivo="Test")
        venta.estado = Venta.Estado.CANCELADA
        venta.save()
        self._crear_venta(monto=10000, usuario=self.vendedor2)

        resp = auth_client(self.gerente).get("/api/dashboard/stats/")
        ventas_dia = resp.data["ventas_dia"]
        self.assertEqual(ventas_dia["total"], 10000)
        self.assertEqual(ventas_dia["total_vendido"], 10000)
        self.assertNotIn("anulaciones", ventas_dia)
        por_vendedor = {row["vendedor"]: row for row in ventas_dia["desglose"]}
        self.assertNotIn("Ana Perez", por_vendedor)
        fila = por_vendedor["Luis Rojas"]
        self.assertEqual(fila["total"], 10000)
        self.assertNotIn("anulaciones", fila)

    def test_dashboard_bajo_minimo(self):
        resp = auth_client(self.gerente).get("/api/dashboard/stock/")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["count"], 1)
        self.assertEqual(resp.data["results"][0]["producto_id"], self.producto.pk)

    def _producto_stock(self, codigo, oem="OEM-H", stock=0, minimo=5, **kwargs):
        producto = Producto.objects.create(
            codigo_producto=codigo, nombre=codigo, oem=oem,
            descripcion="", precio_costo=100, margen_utilidad=Decimal("30"),
            stock_minimo=minimo, stock_maximo=50, proveedor=self.proveedor, **kwargs,
        )
        StockProductoUbicacion.objects.create(
            producto=producto, ubicacion=self.ubicacion, cantidad=stock,
        )
        return producto

    def test_stats_no_incluye_lista_ni_busca_sustitutos(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext
        with CaptureQueriesContext(connection) as queries:
            resp = auth_client(self.gerente).get("/api/dashboard/stats/")
        self.assertNotIn("bajo_minimo", resp.data["stock"])
        self.assertNotIn("productos_en_pedido", resp.data["stock"])
        self.assertEqual(resp.data["stock"]["total_productos"], 1)
        self.assertEqual(resp.data["stock"]["sin_stock"], 0)
        self.assertFalse(any("store_config" in q["sql"] for q in queries))
        self.assertLess(len(resp.content), 2000)

    def test_oem_vacio_o_espacios_no_tiene_sustitutos(self):
        config = StoreConfig.current()
        config.feature_flags = {"oem_stock_substitutes": True}
        config.save()
        for i, oem in enumerate(["", "   "]):
            self._producto_stock(f"ALERTA-{i}", oem=oem)
            self._producto_stock(f"SUSTITUTO-{i}", oem=oem, stock=8)
        resp = auth_client(self.gerente).get("/api/dashboard/stock/")
        for row in resp.data["results"]:
            if not row["oem"].strip():
                self.assertEqual(row["oem_productos"], [])
        self.assertLess(len(resp.content), 2000)

    def test_sustitutos_y_ubicaciones_solo_para_pagina_visible(self):
        config = StoreConfig.current()
        config.feature_flags = {"oem_stock_substitutes": True}
        config.save()
        first = self._producto_stock("A", oem="VISIBLE", stock=0)
        other = self._producto_stock("B", oem="OTRA-PAGINA", stock=0)
        substitute = self._producto_stock("C", oem="VISIBLE", stock=8)
        self._producto_stock("D", oem="OTRA-PAGINA", stock=8)
        # A positive-stock alert on another page must not become a substitute.
        self._producto_stock("E", oem="VISIBLE", stock=1)
        StockProductoUbicacion.objects.create(producto=substitute, ubicacion=None, cantidad=0)
        resp = auth_client(self.gerente).get("/api/dashboard/stock/?page_size=1")
        self.assertEqual(resp.data["count"], 4)
        self.assertEqual(len(resp.data["results"]), 1)
        row = resp.data["results"][0]
        self.assertEqual(row["producto_id"], first.pk)
        self.assertEqual([p["producto_id"] for p in row["oem_productos"]], [substitute.pk])
        self.assertEqual(row["oem_productos"][0]["ubicaciones"], [
            {"nombre": self.ubicacion.nombre, "cantidad": 8}
        ])
        page2 = auth_client(self.gerente).get("/api/dashboard/stock/?page_size=1&page=2")
        self.assertEqual(page2.data["results"][0]["producto_id"], other.pk)

    def test_sustitutos_desactivados_y_alertas_ocultas(self):
        self._producto_stock("C", stock=10)
        self._producto_stock("IGNORADO", ignorar_stock_permanente=True)
        self._producto_stock("MANANA", recordar_stock_desde=timezone.now() + timedelta(days=1))
        resp = auth_client(self.gerente).get("/api/dashboard/stock/")
        self.assertEqual(resp.data["count"], 1)
        self.assertEqual(resp.data["results"][0]["oem_productos"], [])

    def test_paginacion_limite_y_ultima_pagina_tras_borrar_alertas(self):
        for i in range(52):
            self._producto_stock(f"P-{i:03}")
        client = auth_client(self.gerente)
        first = client.get("/api/dashboard/stock/?page_size=999")
        self.assertEqual(len(first.data["results"]), 50)
        last = client.get("/api/dashboard/stock/?page_size=50&page=99")
        self.assertEqual(last.status_code, 200)
        self.assertEqual(len(last.data["results"]), 3)
        self.assertIsNone(last.data["next"])
        self.assertEqual(client.get("/api/dashboard/stock/?page=no").status_code, 404)

    def test_pedido_del_dia_y_roles(self):
        dia = PedidoProveedorDia.objects.create(fecha=timezone.localdate())
        ItemPedidoProveedor.objects.create(dia=dia, producto=self.producto, proveedor=self.proveedor)
        for user in [self.gerente, self.vendedor, self.bodeguero]:
            response = auth_client(user).get("/api/dashboard/stock/")
            self.assertEqual(response.status_code, 200)
            self.assertTrue(response.data["results"][0]["en_pedido"])
        self.assertEqual(self.client.get("/api/dashboard/stock/").status_code, 401)
        unknown = make_user("Vendedor")
        unknown.groups.clear()
        self.assertEqual(auth_client(unknown).get("/api/dashboard/stock/").status_code, 403)

    def test_stock_consultas_no_crecen_por_producto(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext
        config = StoreConfig.current()
        config.feature_flags = {"oem_stock_substitutes": True}
        config.save()
        for i in range(12):
            self._producto_stock(f"ALERTA-{i}", oem=f"OEM-{i}")
            self._producto_stock(f"SUST-{i}", oem=f"OEM-{i}", stock=8)
        client = auth_client(self.gerente)
        with CaptureQueriesContext(connection) as one:
            first = client.get("/api/dashboard/stock/?page_size=1")
        with CaptureQueriesContext(connection) as ten:
            page = client.get("/api/dashboard/stock/?page_size=10")
        self.assertEqual(first.status_code, 200)
        self.assertEqual(page.status_code, 200)
        self.assertEqual(len(page.data["results"]), 10)
        self.assertEqual(len(ten), len(one))
        self.assertLessEqual(len(ten), 8)

    def test_comando_perfila_dashboard_incluyendo_json(self):
        from io import StringIO
        output = StringIO()
        call_command("profile_endpoints", endpoints=["dashboard", "dashboard_stock"],
                     user_id=self.gerente.pk, limit=10, slow=0, stdout=output)
        self.assertEqual(output.getvalue().count("HTTP 200"), 2)
        self.assertIn("incluye JSON", output.getvalue())
        self.assertIn("bytes", output.getvalue())

    def test_stock_vacio(self):
        Producto.objects.filter(pk=self.producto.pk).update(ignorar_stock_permanente=True)
        resp = auth_client(self.gerente).get("/api/dashboard/stock/")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["count"], 0)
        self.assertEqual(resp.data["results"], [])


    def test_dashboard_requiere_auth(self):
        resp = self.client.get("/api/dashboard/stats/")
        self.assertEqual(resp.status_code, 401)


class StoreNameApiTest(TestCase):
    def test_store_name_publico(self):
        from django.test import override_settings

        with override_settings(STORE_NAME="BIOCAR"):
            resp = self.client.get("/api/store-name/")
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp.data["name"], "BIOCAR")

    def test_store_name_sin_auth(self):
        resp = self.client.get("/api/store-name/")
        self.assertEqual(resp.status_code, 200)
        self.assertIn("name", resp.data)


class CierreCajaTest(BaseTest):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.producto = Producto.objects.create(
            nombre="Producto C",
            codigo_producto="PC001",
            oem="OEM-C",
            descripcion="Desc C",
            precio_costo=5000,
            stock_minimo=2,
            stock_maximo=50,
            margen_utilidad=Decimal("30.00"),
            proveedor=cls.proveedor,
        )
        StockProductoUbicacion.objects.create(
            producto=cls.producto, ubicacion=cls.ubicacion, cantidad=100
        )

    def _crear_venta(self, pagos=None, documento=None, monto=None):
        monto = monto or self.producto.precio * 2
        payload = {
            "productos": [
                {
                    "producto_id": self.producto.producto_id,
                    "cantidad": 2,
                    "precio": self.producto.precio,
                }
            ],
            "total": monto,
            "monto_subtotal": monto,
        }
        if pagos is not None:
            payload["pagos"] = pagos
        if documento:
            payload["documento"] = documento
        resp = auth_client(self.vendedor).post("/api/ventas/", payload, format="json")
        self.assertEqual(resp.status_code, 201)
        return resp.data["id"]

    def _crear_pedido_venta(self, metodo_pago="EF", estado_documento="BO"):
        pedido = Pedido.objects.create(
            usuario=self.vendedor,
            nombre_cliente="Cliente X",
            telefono_cliente="99999999",
            monto_subtotal=15000,
            monto_total=15000,
            costo_envio=4500,
            metodo_pago=metodo_pago,
            estado=Pedido.Estado.PENDIENTE_RETIRAR,
            estado_documento=estado_documento,
        )
        venta = Venta.objects.create(
            usuario=self.vendedor,
            monto_total=15000,
            monto_subtotal=15000,
            estado=Venta.Estado.COMPLETADA,
            tipo_documento=Venta.TipoDocumento.PEDIDO,
        )
        pedido.venta = venta
        pedido.save(update_fields=["venta"])
        return venta

    def test_get_cierre_totales_y_breakdown(self):
        self._crear_venta(
            monto=18000,
            pagos=[
                {"metodo_pago": "EF", "monto": 10000},
                {"metodo_pago": "TJ", "monto": 5000},
                {"metodo_pago": "CH", "monto": 3000},
            ],
            documento="FA",
        )
        self._crear_pedido_venta(metodo_pago="EF", estado_documento="BO")

        resp = auth_client(self.gerente).get("/api/cierre-caja/")
        self.assertEqual(resp.status_code, 200)
        stats = resp.data
        self.assertEqual(stats["total_vendido"], 33000)
        self.assertEqual(stats["cantidad_ventas"], 2)
        self.assertEqual(stats["pagos"]["EF"], 25000)
        self.assertEqual(stats["pagos"]["TJ"], 5000)
        self.assertEqual(stats["pagos"]["CH"], 3000)
        self.assertEqual(stats["pagos"]["TR"], 0)
        self.assertEqual(stats["documentos"]["FA"], 18000)
        self.assertEqual(stats["documentos"]["BO"], 15000)
        self.assertFalse(stats["guardado"])

    def test_get_cierre_cuenta_transferencia_cheque_y_otros_de_pedidos(self):
        self._crear_pedido_venta(metodo_pago="TR", estado_documento="OT")
        self._crear_pedido_venta(metodo_pago="CH", estado_documento="OT")

        resp = auth_client(self.gerente).get("/api/cierre-caja/")
        self.assertEqual(resp.status_code, 200)
        stats = resp.data
        self.assertEqual(stats["pagos"]["TR"], 15000)
        self.assertEqual(stats["pagos"]["CH"], 15000)
        self.assertEqual(stats["documentos"]["OT"], 30000)

    def test_cancelar_pedido_lo_excluye_de_totales_y_detalles_cierre(self):
        client = auth_client(self.gerente)
        venta_id = self._crear_venta(
            monto=18000, pagos=[{"metodo_pago": "EF", "monto": 18000}], documento="BO"
        )
        vigente = self._crear_pedido_venta()
        cancelado = self._crear_pedido_venta()
        pedido = cancelado.pedido.get()

        antes = client.get("/api/cierre-caja/")
        self.assertEqual(antes.status_code, 200)
        self.assertEqual(antes.data["total_vendido"], 48000)
        for tipo, clave in (("pago", "EF"), ("documento", "BO")):
            detalle = client.get("/api/cierre-caja/detalle/", {"tipo": tipo, "clave": clave})
            self.assertEqual(detalle.status_code, 200)
            self.assertIn(cancelado.id, {row["id"] for row in detalle.data})

        response = client.post(
            f"/api/pedidos/{pedido.id}/cancelar/", {"motivo": "Cliente desistió"}, format="json"
        )
        self.assertEqual(response.status_code, 200)
        cancelado.refresh_from_db()
        self.assertEqual(cancelado.estado, Venta.Estado.COMPLETADA)
        despues = client.get("/api/cierre-caja/")
        self.assertEqual(despues.status_code, 200)
        for campo in ("total_vendido", "total_final"):
            self.assertEqual(despues.data[campo], 33000)
        self.assertEqual(despues.data["cantidad_ventas"], 2)
        self.assertEqual(despues.data["pagos"]["EF"], 33000)
        self.assertEqual(despues.data["documentos"]["BO"], 33000)
        for tipo, clave in (("pago", "EF"), ("documento", "BO")):
            detalle = client.get("/api/cierre-caja/detalle/", {"tipo": tipo, "clave": clave})
            self.assertEqual(detalle.status_code, 200)
            self.assertEqual({row["id"] for row in detalle.data}, {venta_id, vigente.id})

    def test_cierre_excluye_pedidos_ya_cancelados_e_inactivos(self):
        for cambios in ({"estado": Pedido.Estado.CANCELADO}, {"activo": False}):
            venta = self._crear_pedido_venta(metodo_pago="TJ", estado_documento="SB")
            venta.pedido.update(**cambios)

        client = auth_client(self.gerente)
        response = client.get("/api/cierre-caja/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["total_vendido"], 0)
        self.assertEqual(response.data["total_final"], 0)
        self.assertEqual(response.data["cantidad_ventas"], 0)
        self.assertEqual(response.data["pagos"]["TJ"], 0)
        self.assertEqual(response.data["documentos"]["SIN"], 0)
        for tipo, clave in (("pago", "TJ"), ("documento", "SIN")):
            detalle = client.get("/api/cierre-caja/detalle/", {"tipo": tipo, "clave": clave})
            self.assertEqual(detalle.status_code, 200)
            self.assertEqual(detalle.data, [])

    def test_cancelacion_posterior_conserva_cierre_guardado(self):
        client = auth_client(self.gerente)
        venta = self._crear_pedido_venta(metodo_pago="TR", estado_documento="FA")
        fecha_venta = timezone.localdate() - timedelta(days=1)
        Venta.objects.filter(pk=venta.pk).update(fecha_venta=timezone.now() - timedelta(days=1))
        fecha = {"fecha": fecha_venta.isoformat()}
        anterior = client.post("/api/cierre-caja/", fecha, format="json")
        self.assertEqual(anterior.status_code, 201)
        cierre = CierreCaja.objects.get(pk=anterior.data["cierre_guardado"]["id"])
        valores_guardados = CierreCaja.objects.filter(pk=cierre.pk).values().get()
        self.assertEqual(cierre.total_final, 15000)

        response = client.post(
            f"/api/pedidos/{venta.pedido.get().id}/cancelar/",
            {"motivo": "Cancelado al día siguiente"}, format="json",
        )
        self.assertEqual(response.status_code, 200)
        recalculado = client.get("/api/cierre-caja/", fecha)
        self.assertEqual(recalculado.status_code, 200)
        self.assertEqual(recalculado.data["total_final"], 0)
        nuevo = client.post("/api/cierre-caja/", fecha, format="json")
        self.assertEqual(nuevo.status_code, 201)
        nuevo_cierre = CierreCaja.objects.get(pk=nuevo.data["cierre_guardado"]["id"])
        self.assertEqual(nuevo_cierre.total_vendido, 0)
        self.assertEqual(nuevo_cierre.total_final, 0)
        self.assertEqual(nuevo_cierre.cantidad_ventas, 0)
        self.assertEqual(nuevo_cierre.desglose["pagos"]["TR"], 0)
        self.assertEqual(nuevo_cierre.desglose["documentos"]["FA"], 0)
        self.assertEqual(CierreCaja.objects.filter(pk=cierre.pk).values().get(), valores_guardados)
        historial = client.get("/api/cierre-caja/historial/")
        self.assertEqual(historial.status_code, 200)
        previo = next(row for row in historial.data if row["id"] == cierre.pk)
        self.assertEqual(previo["total_final"], 15000)
        self.assertEqual(previo["pagos"]["TR"], 15000)
        self.assertEqual(previo["documentos"]["FA"], 15000)

    def test_cierre_anulaciones_solo_informativas(self):
        self._crear_venta(monto=18000, pagos=[{"metodo_pago": "EF", "monto": 18000}])
        venta_anulada = Venta.objects.create(
            usuario=self.vendedor,
            monto_total=9000,
            monto_subtotal=9000,
            estado=Venta.Estado.COMPLETADA,
        )
        Anulacion.objects.create(venta=venta_anulada, usuario=self.vendedor, motivo="Test")
        venta_anulada.estado = Venta.Estado.CANCELADA
        venta_anulada.save()

        venta_devuelta = Venta.objects.create(
            usuario=self.vendedor,
            monto_total=12000,
            monto_subtotal=12000,
            estado=Venta.Estado.COMPLETADA,
        )
        Devolucion.objects.create(
            venta=venta_devuelta,
            usuario=self.vendedor,
            motivo="Test",
            monto_devuelto=3000,
        )

        resp = auth_client(self.gerente).get("/api/cierre-caja/")
        stats = resp.data
        self.assertEqual(stats["total_vendido"], 30000)
        self.assertEqual(stats["total_devoluciones"], 3000)
        self.assertEqual(stats["total_anulaciones"], 9000)
        self.assertEqual(stats["total_final"], 27000)

    def test_post_cierre_append_only(self):
        self._crear_venta(monto=18000, pagos=[{"metodo_pago": "TR", "monto": 18000}], documento="OT")
        resp = auth_client(self.gerente).post("/api/cierre-caja/", {}, format="json")
        self.assertEqual(resp.status_code, 201)
        self.assertTrue(resp.data["guardado"])
        self.assertEqual(CierreCaja.objects.count(), 1)

        resp2 = auth_client(self.gerente).post("/api/cierre-caja/", {}, format="json")
        self.assertEqual(resp2.status_code, 201)
        self.assertEqual(CierreCaja.objects.count(), 2)

        historial = auth_client(self.gerente).get("/api/cierre-caja/historial/")
        self.assertEqual(len(historial.data), 2)
        self.assertEqual(historial.data[0]["pagos"]["TR"], 18000)
        self.assertEqual(historial.data[0]["documentos"]["OT"], 18000)

    def test_cierre_solo_gerente_o_encargado(self):
        resp = auth_client(self.vendedor).get("/api/cierre-caja/")
        self.assertEqual(resp.status_code, 403)
        resp = auth_client(self.vendedor).post("/api/cierre-caja/", {}, format="json")
        self.assertEqual(resp.status_code, 403)

    def test_cierre_requiere_auth(self):
        resp = self.client.get("/api/cierre-caja/")
        self.assertEqual(resp.status_code, 401)

    def test_venta_detalle_muestra_pagos_y_documento(self):
        vid = self._crear_venta(
            monto=18000,
            pagos=[
                {"metodo_pago": "EF", "monto": 10000},
                {"metodo_pago": "TJ", "monto": 8000},
            ],
            documento="FA",
        )
        resp = auth_client(self.vendedor).get(f"/api/ventas/{vid}/")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["documento_display"], "Factura")
        pagos = resp.data["pagos"]
        self.assertEqual(len(pagos), 2)
        self.assertEqual(pagos[0]["metodo_pago"], "EF")
        self.assertEqual(pagos[1]["metodo_pago_display"], "Tarjeta")
        self.assertEqual(sum(p["monto"] for p in pagos), 18000)

    def test_venta_pedido_muestra_pago_y_documento_del_pedido(self):
        venta = self._crear_pedido_venta(metodo_pago="TJ", estado_documento="FA")
        resp = auth_client(self.vendedor).get(f"/api/ventas/{venta.id}/")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["documento_display"], "Facturado")
        pagos = resp.data["pagos"]
        self.assertEqual(len(pagos), 1)
        self.assertEqual(pagos[0]["metodo_pago_display"], "Tarjeta")
        self.assertEqual(pagos[0]["monto"], 15000)

    def _get_detalle(self, fecha, tipo, clave=""):
        url = "/api/cierre-caja/detalle/"
        params = [f"fecha={fecha}"]
        if tipo:
            params.append(f"tipo={tipo}")
        if clave:
            params.append(f"clave={clave}")
        return auth_client(self.gerente).get(url + "?" + "&".join(params))

    def test_detalle_pago_efectivo_lista_ventas_y_pedidos(self):
        fecha = timezone.localtime().date().isoformat()
        self._crear_venta(
            monto=18000,
            pagos=[
                {"metodo_pago": "EF", "monto": 10000},
                {"metodo_pago": "TJ", "monto": 5000},
                {"metodo_pago": "CH", "monto": 3000},
            ],
            documento="FA",
        )
        self._crear_venta(monto=9000, pagos=[{"metodo_pago": "EF", "monto": 9000}], documento="BO")
        self._crear_pedido_venta(metodo_pago="EF", estado_documento="BO")

        resp = self._get_detalle(fecha, "pago", "EF")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(resp.data), 3)
        montos = {r["monto"] for r in resp.data}
        self.assertEqual(montos, {10000, 9000, 15000})
        self.assertIn("pedido", {r["tipo"] for r in resp.data})

    def test_detalle_pago_sin_clasificar(self):
        fecha = timezone.localtime().date().isoformat()
        self._crear_venta(monto=12000, pagos=[{"metodo_pago": "TJ", "monto": 12000}])
        Venta.objects.create(
            usuario=self.vendedor,
            monto_total=6000,
            monto_subtotal=6000,
            estado=Venta.Estado.COMPLETADA,
        )

        resp = self._get_detalle(fecha, "pago", "SIN")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(resp.data), 1)
        self.assertEqual(resp.data[0]["monto"], 6000)

    def test_detalle_documento_boleta(self):
        fecha = timezone.localtime().date().isoformat()
        self._crear_venta(monto=18000, pagos=[{"metodo_pago": "EF", "monto": 18000}], documento="FA")
        self._crear_venta(monto=9000, pagos=[{"metodo_pago": "EF", "monto": 9000}], documento="BO")
        self._crear_pedido_venta(metodo_pago="EF", estado_documento="BO")

        resp = self._get_detalle(fecha, "documento", "BO")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(resp.data), 2)
        self.assertEqual(sum(r["monto"] for r in resp.data), 24000)

    def test_detalle_documento_sin_clasificar(self):
        fecha = timezone.localtime().date().isoformat()
        self._crear_venta(monto=12000, pagos=[{"metodo_pago": "TJ", "monto": 12000}], documento="FA")
        Venta.objects.create(
            usuario=self.vendedor,
            monto_total=7000,
            monto_subtotal=7000,
            estado=Venta.Estado.COMPLETADA,
        )
        self._crear_pedido_venta(metodo_pago="EF", estado_documento="SB")

        resp = self._get_detalle(fecha, "documento", "SIN")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(resp.data), 2)
        self.assertEqual(sum(r["monto"] for r in resp.data), 22000)

    def test_detalle_devoluciones_y_anulaciones(self):
        fecha = timezone.localtime().date().isoformat()
        self._crear_venta(monto=18000, pagos=[{"metodo_pago": "EF", "monto": 18000}])
        venta_anulada = Venta.objects.create(
            usuario=self.vendedor,
            monto_total=9000,
            monto_subtotal=9000,
            estado=Venta.Estado.COMPLETADA,
        )
        Anulacion.objects.create(venta=venta_anulada, usuario=self.vendedor, motivo="Motivo anulación")
        venta_devuelta = Venta.objects.create(
            usuario=self.vendedor,
            monto_total=12000,
            monto_subtotal=12000,
            estado=Venta.Estado.COMPLETADA,
            cliente_nombre="Cliente D",
        )
        Devolucion.objects.create(
            venta=venta_devuelta, usuario=self.vendedor, motivo="Motivo devolución", monto_devuelto=3000
        )

        resp = self._get_detalle(fecha, "devolucion")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(resp.data), 1)
        self.assertEqual(resp.data[0]["monto"], 3000)
        self.assertEqual(resp.data[0]["cliente"], "Cliente D")
        self.assertEqual(resp.data[0]["motivo"], "Motivo devolución")

        resp = self._get_detalle(fecha, "anulacion")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(resp.data), 1)
        self.assertEqual(resp.data[0]["monto"], 9000)
        self.assertEqual(resp.data[0]["motivo"], "Motivo anulación")

    def test_cierre_caja_pedido_con_abono_y_retiro_en_dias_distintos(self):
        from vendedorApp.models import PagoVenta

        client_v = auth_client(self.vendedor)
        client_g = auth_client(self.gerente)
        prov = Proveedor.objects.create(nombre="Prov Cierre Pedido")

        resp = client_v.post(
            "/api/pedidos/",
            {
                "nombre_cliente": "Cliente Abono",
                "telefono_cliente": "+56911112222",
                "pagos": [{"metodo_pago": "EF", "monto": 8000}],
                "es_abono": True,
                "estado_documento": "BO",
                "items": [
                    {
                        "codigo_proveedor": "CP-ABONO",
                        "proveedor_id": prov.proveedor_id,
                        "oem": "OEM-ABONO",
                        "nombre": "Repuesto Abono",
                        "precio_costo": 10000,
                        "porcentaje_utilidad": "30.00",
                        "sumar_envio": True,
                    }
                ],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.data)
        pedido = Pedido.objects.get(pk=resp.data["id"])
        ayer = timezone.now() - timedelta(days=1)
        Venta.objects.filter(pk=pedido.venta_id).update(fecha_venta=ayer)
        PagoVenta.objects.filter(venta_id=pedido.venta_id).update(fecha_pago=ayer)

        # Hoy se retira pagando el saldo pendiente ($12000) con Tarjeta
        resp_ret = client_v.post(
            f"/api/pedidos/{pedido.id}/marcar-retiro/",
            {
                "persona_retiro": "Cliente Abono",
                "pagos": [{"metodo_pago": "TJ", "monto": 12000}],
            },
            format="json",
        )
        self.assertEqual(resp_ret.status_code, 200, resp_ret.data)

        fecha_ayer = timezone.localtime(ayer).date().isoformat()
        fecha_hoy = timezone.localdate().isoformat()

        cierre_ayer = client_g.get("/api/cierre-caja/", {"fecha": fecha_ayer})
        self.assertEqual(cierre_ayer.status_code, 200)
        self.assertEqual(cierre_ayer.data["total_vendido"], 8000)
        self.assertEqual(cierre_ayer.data["pagos"]["EF"], 8000)
        self.assertEqual(cierre_ayer.data["pagos"]["TJ"], 0)

        cierre_hoy = client_g.get("/api/cierre-caja/", {"fecha": fecha_hoy})
        self.assertEqual(cierre_hoy.status_code, 200)
        self.assertEqual(cierre_hoy.data["total_vendido"], 12000)
        self.assertEqual(cierre_hoy.data["pagos"]["EF"], 0)
        self.assertEqual(cierre_hoy.data["pagos"]["TJ"], 12000)

    def test_detalle_cierre_validaciones_y_permisos(self):
        resp = self._get_detalle("2026-01-01", "pago", "ZZ")
        self.assertEqual(resp.status_code, 400)
        resp = self._get_detalle("2026-01-01", "foo")
        self.assertEqual(resp.status_code, 400)
        resp = auth_client(self.vendedor).get("/api/cierre-caja/detalle/?fecha=2026-01-01&tipo=pago&clave=EF")
        self.assertEqual(resp.status_code, 403)
        resp = self.client.get("/api/cierre-caja/detalle/?fecha=2026-01-01&tipo=pago&clave=EF")
        self.assertEqual(resp.status_code, 401)


class ReportesPersonalizadosApiTest(BaseTest):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.encargado = make_user("Encargado")
        cls.ubicacion2 = Ubicacion.objects.create(nombre="Bodega Sur")
        cls.producto = Producto.objects.create(
            nombre="Filtro Aire",
            codigo_producto="FA-001",
            oem="OEM-001",
            descripcion="Desc",
            precio_costo=5000,
            stock_minimo=1,
            stock_maximo=20,
            margen_utilidad=Decimal("30.00"),
            proveedor=cls.proveedor,
        )
        cls.stock_ubic1 = StockProductoUbicacion.objects.create(
            producto=cls.producto, ubicacion=cls.ubicacion, cantidad=4
        )
        cls.stock_ubic2 = StockProductoUbicacion.objects.create(
            producto=cls.producto, ubicacion=cls.ubicacion2, cantidad=6
        )

        factura_vieja = Factura.objects.create(
            numero_factura=100, proveedor=cls.proveedor, fecha=date(2026, 1, 10)
        )
        DetalleFactura.objects.create(
            factura=factura_vieja, producto=cls.producto, cantidad=10, costo_compra=4000
        )
        factura_reciente = Factura.objects.create(
            numero_factura=200, proveedor=cls.proveedor, fecha=date(2026, 3, 15)
        )
        DetalleFactura.objects.create(
            factura=factura_reciente, producto=cls.producto, cantidad=8, costo_compra=5000
        )

    def _venta(self, fecha, subtotal=20000):
        venta = Venta.objects.create(
            usuario=self.vendedor,
            fecha_venta=fecha,
            monto_total=subtotal,
            monto_subtotal=subtotal,
            estado=Venta.Estado.COMPLETADA,
            tipo_documento=Venta.TipoDocumento.VENTA,
            documento=Venta.Documento.BOLETA,
        )
        DetalleVenta.objects.create(
            venta=venta,
            producto=self.producto,
            ubicacion=self.ubicacion,
            cantidad=2,
            precio_unitario=subtotal // 2,
            subtotal=subtotal,
        )
        return venta

    def test_schema_requiere_rol_gestion(self):
        self.assertEqual(
            auth_client(self.vendedor).get("/api/reportes/custom/schema/").status_code, 403
        )
        self.assertEqual(
            auth_client(self.bodeguero).get("/api/reportes/custom/schema/").status_code, 403
        )

    def test_schema_para_gerente(self):
        resp = auth_client(self.gerente).get("/api/reportes/custom/schema/")
        self.assertEqual(resp.status_code, 200)
        datasets = {d["key"] for d in resp.data["datasets"]}
        self.assertIn("productos", datasets)
        self.assertIn("ventas", datasets)

    def test_query_acceso_encargado_y_gerente(self):
        self.assertEqual(
            auth_client(self.encargado).get("/api/reportes/custom/query/?dataset=productos").status_code,
            200,
        )
        self.assertEqual(
            auth_client(self.vendedor).get("/api/reportes/custom/query/?dataset=productos").status_code,
            403,
        )

    def test_productos_query_stock_por_ubicacion_y_ultima_factura(self):
        fields = (
            "codigo_producto,stock_actual,"
            f"stock_ubic_{self.ubicacion.id},stock_ubic_{self.ubicacion2.id},"
            "ultima_factura_fecha,ultima_factura_numero"
        )
        resp = auth_client(self.gerente).get(
            f"/api/reportes/custom/query/?dataset=productos&fields={fields}"
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.data
        self.assertEqual(data["total"], 1)
        fila = data["rows"][0]
        self.assertEqual(fila["stock_actual"], 10)
        self.assertEqual(fila[f"stock_ubic_{self.ubicacion.id}"], 4)
        self.assertEqual(fila[f"stock_ubic_{self.ubicacion2.id}"], 6)
        self.assertEqual(fila["ultima_factura_numero"], 200)
        self.assertEqual(str(fila["ultima_factura_fecha"]), "2026-03-15")

    def test_productos_filtro_ubicaciones_no_duplica_stock(self):
        resp = auth_client(self.gerente).get(
            f"/api/reportes/custom/query/"
            f"?dataset=productos&ubicaciones={self.ubicacion2.id}&fields=codigo_producto,stock_actual"
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["total"], 1)
        self.assertEqual(resp.data["rows"][0]["stock_actual"], 10)

    def test_productos_filtro_ubicaciones_sin_coincidencia(self):
        vacia = Ubicacion.objects.create(nombre="Sin productos")
        resp = auth_client(self.gerente).get(
            f"/api/reportes/custom/query/?dataset=productos&ubicaciones={vacia.id}&fields=codigo_producto"
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["total"], 0)

    def test_ventas_query_rango_fechas(self):
        self._venta(datetime(2026, 5, 10, 12, 0), subtotal=20000)
        self._venta(datetime(2026, 6, 20, 12, 0), subtotal=30000)
        fields = "fecha_venta,vendedor,producto_nombre,cantidad,subtotal"
        resp = auth_client(self.gerente).get(
            f"/api/reportes/custom/query/?dataset=ventas&fields={fields}"
            "&fecha_desde=2026-06-01&fecha_hasta=2026-06-30"
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["total"], 1)
        fila = resp.data["rows"][0]
        self.assertEqual(fila["subtotal"], 30000)
        self.assertEqual(fila["vendedor"], "Ana Perez")

    def test_ventas_query_excluye_cotizaciones(self):
        self._venta(datetime(2026, 5, 10, 12, 0))
        cotizacion = Venta.objects.create(
            usuario=self.vendedor,
            fecha_venta=datetime(2026, 5, 11, 12, 0),
            monto_total=99000,
            estado=Venta.Estado.COMPLETADA,
            tipo_documento=Venta.TipoDocumento.COTIZACION,
        )
        DetalleVenta.objects.create(
            venta=cotizacion,
            producto=self.producto,
            cantidad=1,
            precio_unitario=99000,
            subtotal=99000,
        )
        resp = auth_client(self.gerente).get(
            "/api/reportes/custom/query/?dataset=ventas&fields=subtotal"
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["total"], 1)
        self.assertEqual(resp.data["rows"][0]["subtotal"], 20000)

    def test_export_csv_productos(self):
        resp = auth_client(self.gerente).get(
            "/api/reportes/custom/export/?dataset=productos&fields=codigo_producto,nombre,precio_costo"
        )
        self.assertEqual(resp.status_code, 200)
        self.assertIn("text/csv", resp["Content-Type"])
        self.assertIn("attachment", resp["Content-Disposition"])
        body = resp.content.decode("utf-8-sig")
        lines = [line for line in body.strip().splitlines() if line]
        self.assertEqual(lines[0], "Código;Nombre;Precio costo")
        self.assertIn("FA-001", lines[1])

    def test_export_denegado_vendedor(self):
        resp = auth_client(self.vendedor).get("/api/reportes/custom/export/?dataset=productos")
        self.assertEqual(resp.status_code, 403)

    def test_dataset_invalido(self):
        resp = auth_client(self.gerente).get("/api/reportes/custom/query/?dataset=nope")
        self.assertEqual(resp.status_code, 400)

    def test_fecha_invalida(self):
        resp = auth_client(self.gerente).get(
            "/api/reportes/custom/query/?dataset=ventas&fields=subtotal&fecha_desde=ayer"
        )
        self.assertEqual(resp.status_code, 400)

    def test_productos_stock_en_fecha(self):
        hace5 = timezone.now() - timedelta(days=5)
        hace2 = timezone.now() - timedelta(days=2)
        StockHistorico.objects.create(
            stock=self.stock_ubic1, cantidad=4, fecha=hace5
        )
        StockHistorico.objects.create(
            stock=self.stock_ubic2, cantidad=6, fecha=hace5
        )
        StockHistorico.objects.create(
            stock=self.stock_ubic1, cantidad=9, fecha=hace2
        )

        fecha = (timezone.now() - timedelta(days=3)).date()
        fields = f"stock_actual,stock_ubic_{self.ubicacion.id},stock_ubic_{self.ubicacion2.id}"
        resp = auth_client(self.gerente).get(
            f"/api/reportes/custom/query/?dataset=productos&stock_fecha={fecha.isoformat()}&fields={fields}"
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["total"], 1)
        fila = resp.data["rows"][0]
        self.assertEqual(fila["stock_actual"], 10)
        self.assertEqual(fila[f"stock_ubic_{self.ubicacion.id}"], 4)
        self.assertEqual(fila[f"stock_ubic_{self.ubicacion2.id}"], 6)

    def test_productos_stock_actual_sin_fecha(self):
        fields = f"stock_actual,stock_ubic_{self.ubicacion.id}"
        resp = auth_client(self.gerente).get(
            f"/api/reportes/custom/query/?dataset=productos&fields={fields}"
        )
        self.assertEqual(resp.status_code, 200)
        fila = resp.data["rows"][0]
        self.assertEqual(fila["stock_actual"], 10)
        self.assertEqual(fila[f"stock_ubic_{self.ubicacion.id}"], 4)

    def test_query_solo_columna_agregada(self):
        resp = auth_client(self.gerente).get(
            "/api/reportes/custom/query/?dataset=productos&fields=stock_actual"
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["total"], 1)
        self.assertEqual(resp.data["rows"][0], {"stock_actual": 10})

    def test_productos_solo_con_stock(self):
        sin_stock = Producto.objects.create(
            nombre="Sin Stock",
            codigo_producto="SS-001",
            oem="OEM-SS",
            descripcion="Desc",
            precio_costo=1000,
            stock_minimo=1,
            stock_maximo=10,
            margen_utilidad=Decimal("30.00"),
            proveedor=self.proveedor,
        )
        StockProductoUbicacion.objects.create(
            producto=sin_stock, ubicacion=self.ubicacion, cantidad=0
        )
        resp = auth_client(self.gerente).get(
            "/api/reportes/custom/query/?dataset=productos&con_stock=true&fields=codigo_producto"
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["total"], 1)
        self.assertEqual(resp.data["rows"][0]["codigo_producto"], "FA-001")

    def test_productos_solo_sin_stock(self):
        sin_stock = Producto.objects.create(
            nombre="Sin Stock",
            codigo_producto="SS-002",
            oem="OEM-SS",
            descripcion="Desc",
            precio_costo=1000,
            stock_minimo=1,
            stock_maximo=10,
            margen_utilidad=Decimal("30.00"),
            proveedor=self.proveedor,
        )
        StockProductoUbicacion.objects.create(
            producto=sin_stock, ubicacion=self.ubicacion, cantidad=0
        )
        resp = auth_client(self.gerente).get(
            "/api/reportes/custom/query/?dataset=productos&sin_stock=true&fields=codigo_producto"
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["total"], 1)
        self.assertEqual(resp.data["rows"][0]["codigo_producto"], "SS-002")

    def test_productos_sin_stock_en_fecha(self):
        hace5 = timezone.now() - timedelta(days=5)
        StockHistorico.objects.create(
            stock=self.stock_ubic1, cantidad=0, fecha=hace5
        )
        fecha = (timezone.now() - timedelta(days=3)).date()
        resp = auth_client(self.gerente).get(
            f"/api/reportes/custom/query/?dataset=productos&stock_fecha={fecha.isoformat()}"
            "&sin_stock=true&fields=codigo_producto"
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["total"], 1)

    def test_stock_fecha_invalida(self):
        resp = auth_client(self.gerente).get(
            "/api/reportes/custom/query/?dataset=productos&stock_fecha=mal"
        )
        self.assertEqual(resp.status_code, 400)


class StockHistoricoSignalTest(BaseTest):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.producto = Producto.objects.create(
            nombre="Bujia",
            codigo_producto="BU-001",
            oem="OEM-BU",
            descripcion="Desc",
            precio_costo=3000,
            stock_minimo=1,
            stock_maximo=20,
            margen_utilidad=Decimal("30.00"),
            proveedor=cls.proveedor,
        )

    def test_registra_al_crear_y_modificar(self):
        stock = StockProductoUbicacion.objects.create(
            producto=self.producto, ubicacion=self.ubicacion, cantidad=3
        )
        self.assertEqual(StockHistorico.objects.filter(stock__producto=self.producto).count(), 1)
        self.assertEqual(
            StockHistorico.objects.filter(stock__producto=self.producto).first().cantidad, 3
        )

        stock.cantidad = 5
        stock.save()
        self.assertEqual(StockHistorico.objects.filter(stock__producto=self.producto).count(), 2)
        self.assertEqual(
            StockHistorico.objects.filter(stock__producto=self.producto).order_by("-id").first().cantidad,
            5,
        )

    def test_no_registra_si_cantidad_no_cambia(self):
        stock = StockProductoUbicacion.objects.create(
            producto=self.producto, ubicacion=self.ubicacion, cantidad=3
        )
        stock.save()
        stock.save()
        self.assertEqual(StockHistorico.objects.filter(stock__producto=self.producto).count(), 1)

    def test_factura_registra_historial(self):
        StockHistorico.objects.all().delete()
        client = auth_client(self.gerente)
        resp = client.post(
            "/api/facturas/",
            {
                "numero_factura": 9001,
                "proveedor_id": self.proveedor.proveedor_id,
                "fecha": "2026-08-11",
                "productos": [
                    {"producto_id": self.producto.producto_id, "precio": 3000, "cantidad": 4}
                ],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201)
        historial = StockHistorico.objects.filter(stock__producto=self.producto)
        self.assertEqual(historial.count(), 1)
        self.assertEqual(historial.first().cantidad, 4)


class CatalogoPublicoApiTest(BaseTest):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.freno = Producto.objects.create(
            nombre="Pastilla de freno",
            codigo_producto="PF-001",
            oem="OEM-FRENO",
            oem_alternativo="ALT-FRENO",
            marca="Bosch",
            descripcion="Pastilla de freno delantero",
            precio_costo=5000,
            stock_minimo=2,
            stock_maximo=50,
            margen_utilidad=Decimal("30.00"),
            proveedor=cls.proveedor,
        )
        StockProductoUbicacion.objects.create(
            producto=cls.freno, ubicacion=cls.ubicacion, cantidad=4
        )
        cls.filtro = Producto.objects.create(
            nombre="Filtro de aceite",
            codigo_producto="FA-002",
            oem="OEM-FILTRO",
            marca="Mann",
            descripcion="Filtro de aceite motor",
            precio_costo=3000,
            stock_minimo=1,
            stock_maximo=40,
            margen_utilidad=Decimal("25.00"),
            proveedor=cls.proveedor,
        )

    def test_list_sin_auth(self):
        resp = self.client.get("/api/publico/catalogo/")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["count"], 2)
        nombres = {p["nombre"] for p in resp.data["results"]}
        self.assertEqual(nombres, {"Pastilla de freno", "Filtro de aceite"})

    def test_no_expone_datos_internos(self):
        resp = self.client.get("/api/publico/catalogo/")
        item = resp.data["results"][0]
        for campo in ["precio_costo", "margen_utilidad", "proveedor", "proveedor_nombre", "codigo_proveedor", "stock_minimo", "stock_maximo"]:
            self.assertNotIn(campo, item)
        self.assertIn("stock_actual", item)
        self.assertIn("precio", item)

    def test_detalle_sin_auth_con_ubicaciones(self):
        resp = self.client.get(f"/api/publico/catalogo/{self.freno.producto_id}/")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["producto_id"], self.freno.producto_id)
        self.assertEqual(resp.data["stock_actual"], 4)
        self.assertEqual(resp.data["ubicaciones_stock"], [
            {"ubicacion_id": self.ubicacion.id, "nombre": "Bodega Central", "cantidad": 4}
        ])

    def test_busqueda_texto(self):
        resp = self.client.get("/api/publico/catalogo/?texto=freno")
        self.assertEqual(resp.data["count"], 1)
        self.assertEqual(resp.data["results"][0]["nombre"], "Pastilla de freno")

    def test_filtro_marca(self):
        resp = self.client.get("/api/publico/catalogo/?marca=mann")
        self.assertEqual(resp.data["count"], 1)
        self.assertEqual(resp.data["results"][0]["marca"], "Mann")

    def test_filtro_oem(self):
        resp = self.client.get("/api/publico/catalogo/?oem=OEM-FRENO")
        self.assertEqual(resp.data["count"], 1)
        self.assertEqual(resp.data["results"][0]["codigo_producto"], "PF-001")

    def test_con_stock(self):
        resp = self.client.get("/api/publico/catalogo/?con_stock=true")
        self.assertEqual(resp.data["count"], 1)
        self.assertEqual(resp.data["results"][0]["stock_actual"], 4)

    def test_marcas(self):
        resp = self.client.get("/api/publico/catalogo/marcas/")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["marcas"], ["Bosch", "Mann"])

    def test_oems(self):
        resp = self.client.get("/api/publico/catalogo/oems/")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["oems"], ["OEM-FILTRO", "OEM-FRENO"])


class CruceDiaTest(BaseTest):
    """Failsafe del cambio de hora: un registro creado después del cambio de
    día local (20:00 invierno / 21:00 verano) cae en el día UTC siguiente y
    queda atribuido al día equivocado en cierres/reportes. El failsafe debe
    detectarlo sin alterar datos ni bloquear la operación."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.tz_santiago = ZoneInfo("America/Santiago")
        cls.producto = Producto.objects.create(
            nombre="Producto Cruce",
            codigo_producto="PX001",
            oem="OEM-X",
            descripcion="Desc X",
            precio_costo=5000,
            stock_minimo=2,
            stock_maximo=50,
            margen_utilidad=Decimal("30.00"),
            proveedor=cls.proveedor,
        )
        StockProductoUbicacion.objects.create(
            producto=cls.producto, ubicacion=cls.ubicacion, cantidad=100
        )

    def _fecha_base(self):
        """Fecha pasada (hace 30 días) para que quepa en la ventana --days."""
        return timezone.localdate() - timedelta(days=30)

    def _instante_peligro(self):
        # 21:30 local cruza el día UTC en cualquier época del año:
        # invierno (UTC-4) → 01:30 UTC del día siguiente; verano (UTC-3) → 00:30.
        base = self._fecha_base()
        return datetime(base.year, base.month, base.day, 21, 30, tzinfo=self.tz_santiago)

    def _normalizar_fechas_setup(self):
        # Registros heredados del setUp (fecha = ahora): se fijan a mediodía
        # local para que nunca crucen el día, independiente de cuándo corran
        # los tests.
        base = self._fecha_base()
        seguro = datetime(base.year, base.month, base.day, 12, 0, tzinfo=self.tz_santiago)
        Venta.objects.update(fecha_venta=seguro)
        Devolucion.objects.update(fecha_devolucion=seguro)
        Anulacion.objects.update(fecha_anulacion=seguro)

    def _payload_venta(self):
        return {
            "productos": [
                {
                    "producto_id": self.producto.producto_id,
                    "cantidad": 1,
                    "precio": self.producto.precio,
                }
            ],
            "total": self.producto.precio,
            "monto_subtotal": self.producto.precio,
        }

    def _patch_fecha_default(self, instante):
        """Parchea el default de `fecha_venta` al instante indicado.

        Se patchea `_get_default` y no `default`: Django lo resuelve como
        cached_property en el field al primer uso, por lo que cambiar
        `default` no tendría efecto si otro test ya creó una venta antes.
        """
        field = Venta._meta.get_field("fecha_venta")
        return patch.object(field, "_get_default", lambda: instante)

    def test_cruce_de_dia_fronteras(self):
        # Invierno (UTC-4): la frontera local es a las 20:00
        self.assertFalse(cruce_de_dia(datetime(2026, 6, 15, 19, 30, tzinfo=self.tz_santiago)))
        self.assertTrue(cruce_de_dia(datetime(2026, 6, 15, 20, 30, tzinfo=self.tz_santiago)))
        # Verano (UTC-3): la frontera local es a las 21:00
        self.assertFalse(cruce_de_dia(datetime(2026, 9, 10, 20, 30, tzinfo=self.tz_santiago)))
        self.assertTrue(cruce_de_dia(datetime(2026, 9, 10, 21, 30, tzinfo=self.tz_santiago)))

    def test_cruce_de_dia_rechaza_naive(self):
        self.assertFalse(cruce_de_dia(None))
        self.assertFalse(cruce_de_dia(datetime(2026, 6, 15, 21, 30)))
        # date puro (p.ej. Factura.fecha, DateField): ya es fecha de negocio
        self.assertFalse(cruce_de_dia(date(2026, 6, 15)))

    def test_venta_tardia_registra_advertencia(self):
        instante = self._instante_peligro()
        with self._patch_fecha_default(instante):
            with self.assertLogs("vendedorApp.timezone_guard", level="WARNING") as logs:
                resp = auth_client(self.vendedor).post(
                    "/api/ventas/", self._payload_venta(), format="json"
                )
        self.assertEqual(resp.status_code, 201)
        self.assertTrue(any("CRUCE DE DIA" in line for line in logs.output))

    def test_venta_horario_normal_sin_advertencia(self):
        base = self._fecha_base()
        instante = datetime(base.year, base.month, base.day, 15, 0, tzinfo=self.tz_santiago)
        with self._patch_fecha_default(instante):
            with self.assertNoLogs("vendedorApp.timezone_guard", level="WARNING"):
                resp = auth_client(self.vendedor).post(
                    "/api/ventas/", self._payload_venta(), format="json"
                )
        self.assertEqual(resp.status_code, 201)

    def test_cierre_reporta_cruce_dia(self):
        instante = self._instante_peligro()
        fecha_utc = instante.astimezone(dt_timezone.utc).date()

        venta = Venta.objects.create(
            usuario=self.vendedor,
            monto_total=10000,
            monto_subtotal=10000,
            estado=Venta.Estado.COMPLETADA,
            tipo_documento=Venta.TipoDocumento.VENTA,
            fecha_venta=instante,
        )
        venta_dev = Venta.objects.create(
            usuario=self.vendedor,
            monto_total=5000,
            monto_subtotal=5000,
            estado=Venta.Estado.COMPLETADA,
            fecha_venta=instante,
        )
        devolucion = Devolucion.objects.create(
            venta=venta_dev, usuario=self.vendedor, motivo="Test", monto_devuelto=1000
        )
        # fecha_devolucion es auto_now_add: se retrodata vía update
        Devolucion.objects.filter(pk=devolucion.pk).update(fecha_devolucion=instante)

        resp = auth_client(self.gerente).get(
            f"/api/cierre-caja/?fecha={fecha_utc.isoformat()}"
        )
        self.assertEqual(resp.status_code, 200)
        cruce = resp.data["cruce_dia"]
        # Ambas ventas (la directa y la de la devolución) cruzan el día UTC
        self.assertEqual(cruce["ventas"], 2)
        self.assertEqual(cruce["devoluciones"], 1)
        self.assertEqual(cruce["anulaciones"], 0)
        self.assertEqual(cruce["total"], 3)
        tipos = {(r["tipo"], r["id"]) for r in cruce["detalle"]}
        self.assertIn(("venta", venta.pk), tipos)
        self.assertIn(("venta", venta_dev.pk), tipos)
        self.assertIn(("devolucion", devolucion.pk), tipos)
        detalle_venta = next(r for r in cruce["detalle"] if r["tipo"] == "venta")
        self.assertTrue(detalle_venta["fecha_local"].startswith(instante.date().isoformat()))
        self.assertEqual(detalle_venta["monto"], 10000)

    def test_cierre_normal_sin_cruce(self):
        self._normalizar_fechas_setup()
        base = self._fecha_base()
        fecha = base
        Venta.objects.create(
            usuario=self.vendedor,
            monto_total=10000,
            monto_subtotal=10000,
            estado=Venta.Estado.COMPLETADA,
            tipo_documento=Venta.TipoDocumento.VENTA,
            fecha_venta=datetime(base.year, base.month, base.day, 12, 0, tzinfo=self.tz_santiago),
        )
        resp = auth_client(self.gerente).get(f"/api/cierre-caja/?fecha={fecha.isoformat()}")
        self.assertEqual(resp.status_code, 200)
        cruce = resp.data["cruce_dia"]
        self.assertEqual(cruce["total"], 0)
        self.assertEqual(cruce["detalle"], [])

    def test_audit_cruce_fecha_detecta_y_sale_1(self):
        self._normalizar_fechas_setup()
        Venta.objects.create(
            usuario=self.vendedor,
            monto_total=10000,
            monto_subtotal=10000,
            estado=Venta.Estado.COMPLETADA,
            fecha_venta=self._instante_peligro(),
        )
        with self.assertRaises(SystemExit) as cm:
            call_command("audit_cruce_fecha", "--days", "365")
        self.assertEqual(cm.exception.code, 1)

    def test_audit_cruce_fecha_limpio_no_sale(self):
        self._normalizar_fechas_setup()
        call_command("audit_cruce_fecha", "--days", "365")


class ProductoEliminadoApiTest(BaseTest):
    def test_delete_archives_product_hides_from_api_preserves_history_and_frees_code(self):
        from vendedorApp.models import ProductoEliminado

        producto = Producto.objects.create(
            nombre="Filtro Archivado",
            codigo_producto="ARCH-001",
            oem="OEM-ARCH-001",
            descripcion="Desc archivado",
            precio_costo=5000,
            stock_minimo=1,
            stock_maximo=20,
            margen_utilidad=Decimal("30.00"),
            proveedor=self.proveedor,
        )
        StockProductoUbicacion.objects.create(
            producto=producto, ubicacion=self.ubicacion, cantidad=6
        )
        venta = Venta.objects.create(
            usuario=self.vendedor,
            monto_total=7700,
            monto_subtotal=7700,
            estado=Venta.Estado.COMPLETADA,
        )
        detalle_venta = DetalleVenta.objects.create(
            venta=venta,
            producto=producto,
            ubicacion=self.ubicacion,
            cantidad=1,
            precio_unitario=7700,
            subtotal=7700,
        )
        devolucion = Devolucion.objects.create(
            venta=venta,
            usuario=self.gerente,
            motivo="Prueba",
            monto_devuelto=7700,
        )
        detalle_dev = DetalleDevolucion.objects.create(
            devolucion=devolucion,
            producto=producto,
            cantidad=1,
            precio_unitario=7700,
        )

        client = auth_client(self.gerente)
        total_before = client.get("/api/dashboard/stats/").data["stock"]["total_productos"]
        resp = client.delete(f"/api/productos/{producto.producto_id}/")
        self.assertEqual(resp.status_code, 204)
        total_after = client.get("/api/dashboard/stats/").data["stock"]["total_productos"]
        self.assertEqual(total_after, total_before - 1)

        # Archived into ProductoEliminado with stock snapshot & user
        eliminado = ProductoEliminado.objects.get(producto_id_original=producto.producto_id)
        self.assertEqual(eliminado.codigo_producto, "ARCH-001")
        self.assertEqual(eliminado.nombre, "Filtro Archivado")
        self.assertEqual(eliminado.stock_total, 6)
        self.assertEqual(eliminado.eliminado_por, self.gerente)
        self.assertEqual(len(eliminado.stocks_ubicacion_snapshot), 1)

        # Hidden from default queryset, API list, detail, por-codigo, and public catalog
        self.assertFalse(Producto.objects.filter(pk=producto.producto_id).exists())
        self.assertTrue(Producto.all_objects.filter(pk=producto.producto_id, eliminado=True).exists())
        self.assertEqual(client.get(f"/api/productos/{producto.producto_id}/").status_code, 404)
        por_codigo = client.get("/api/productos/por-codigo/?codigo=ARCH-001")
        self.assertFalse(por_codigo.data["encontrado"])
        catalogo = self.client.get("/api/publico/catalogo/?texto=ARCH-001")
        self.assertEqual(catalogo.status_code, 200)
        self.assertEqual(catalogo.data["count"], 0)

        # Historical sales & returns remain intact and resolvable
        detalle_venta.refresh_from_db()
        detalle_dev.refresh_from_db()
        self.assertEqual(detalle_venta.producto.pk, producto.producto_id)
        self.assertEqual(detalle_dev.producto.pk, producto.producto_id)

        # Original codigo_producto is freed for reuse
        nuevo = Producto.objects.create(
            nombre="Filtro Nuevo Mismo Codigo",
            codigo_producto="ARCH-001",
            oem="OEM-NEW",
            descripcion="Nuevo",
            precio_costo=6000,
            stock_minimo=1,
            stock_maximo=10,
            margen_utilidad=Decimal("30.00"),
            proveedor=self.proveedor,
        )
        self.assertEqual(nuevo.codigo_producto, "ARCH-001")

        # Restoring while code is taken raises ValueError
        with self.assertRaises(ValueError):
            eliminado.restaurar()

        # Once code is free again, restaurar() brings the original product back
        nuevo.codigo_producto = "ARCH-001-NEW"
        nuevo.save()
        restored = eliminado.restaurar()
        self.assertEqual(restored.pk, producto.producto_id)
        self.assertEqual(restored.codigo_producto, "ARCH-001")
        self.assertFalse(restored.eliminado)
        self.assertFalse(ProductoEliminado.objects.filter(producto_id_original=producto.producto_id).exists())
        self.assertEqual(client.get(f"/api/productos/{producto.producto_id}/").status_code, 200)

    def test_cotizacion_retrieve_exposes_live_stock_price_and_deleted_status(self):
        from vendedorApp.models import ProductoEliminado

        p_precio = Producto.objects.create(
            nombre="Filtro Precio",
            codigo_producto="COT-PRC-1",
            oem="OEM-COT-1",
            descripcion="Desc",
            precio_costo=5000,
            stock_minimo=1,
            stock_maximo=10,
            margen_utilidad=Decimal("30.00"),
            proveedor=self.proveedor,
        )
        p_stock = Producto.objects.create(
            nombre="Filtro Sin Stock",
            codigo_producto="COT-STK-1",
            oem="OEM-COT-2",
            descripcion="Desc",
            precio_costo=4000,
            stock_minimo=1,
            stock_maximo=10,
            margen_utilidad=Decimal("30.00"),
            proveedor=self.proveedor,
        )
        StockProductoUbicacion.objects.create(producto=p_precio, ubicacion=self.ubicacion, cantidad=5)
        stock_row = StockProductoUbicacion.objects.create(producto=p_stock, ubicacion=self.ubicacion, cantidad=2)

        cot = Venta.objects.create(
            usuario=self.vendedor,
            monto_total=p_precio.precio + p_stock.precio,
            monto_subtotal=p_precio.precio + p_stock.precio,
            estado=Venta.Estado.COMPLETADA,
            tipo_documento=Venta.TipoDocumento.COTIZACION,
        )
        DetalleVenta.objects.create(
            venta=cot, producto=p_precio, cantidad=1, precio_unitario=p_precio.precio, subtotal=p_precio.precio
        )
        DetalleVenta.objects.create(
            venta=cot, producto=p_stock, cantidad=2, precio_unitario=p_stock.precio, subtotal=p_stock.precio * 2
        )

        # Simulate price increase on p_precio and stock depletion + archive on p_stock
        precio_original = p_precio.precio
        p_precio.precio_costo = 8000
        p_precio.save()
        self.assertNotEqual(p_precio.precio, precio_original)

        stock_row.cantidad = 0
        stock_row.save()
        ProductoEliminado.archivar(p_stock, usuario=self.gerente)

        resp = auth_client(self.vendedor).get(f"/api/ventas/{cot.id}/")
        self.assertEqual(resp.status_code, 200)
        detalles_by_prod = {d["producto"]: d for d in resp.data["detalles"]}

        d_precio = detalles_by_prod[p_precio.producto_id]
        self.assertEqual(d_precio["precio_unitario"], precio_original)
        self.assertEqual(d_precio["producto_precio_actual"], p_precio.precio)
        self.assertEqual(d_precio["producto_stock_actual"], 5)
        self.assertFalse(d_precio["producto_eliminado"])

        d_stock = detalles_by_prod[p_stock.producto_id]
        self.assertEqual(d_stock["producto_stock_actual"], 0)
        self.assertTrue(d_stock["producto_eliminado"])
