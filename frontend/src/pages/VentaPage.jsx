import { escapeHtml } from "../lib/html";
import { useCallback, useEffect, useRef, useState } from "react";
import { useSearchParams } from "react-router-dom";
import PageCard from "../components/PageCard";
import { usePageTitle } from "../lib/usePageTitle";
import { apiRequest, ApiError } from "../lib/api";
import { getTaxPercent } from "../lib/tax";
import { getStoreName } from "../lib/storeName";
import { getStoreConfig, fetchStoreConfig } from "../lib/store";
import { useDebounce } from "../lib/hooks";
import { getUser, isGerente } from "../lib/auth";
import StepperInput from "../components/StepperInput";
import QuickStockModal from "../components/QuickStockModal";
import QuickPrecioCostoModal from "../components/QuickPrecioCostoModal";

const VENTA_STORAGE_KEY = "bazpos_venta_pending";
const ESPERAS_REINTENTO = [1000, 2000, 4000];

function generarClaveIdempotencia() {
  if (typeof crypto !== "undefined" && crypto.randomUUID) {
    return crypto.randomUUID();
  }
  return `idem-${Date.now()}-${Math.random().toString(36).slice(2)}`;
}

function readStoredVenta() {
  try {
    const saved = localStorage.getItem(VENTA_STORAGE_KEY);
    if (saved) {
      const parsed = JSON.parse(saved);
      return {
        carro: Array.isArray(parsed.carro) ? parsed.carro : [],
        descuentoPorcentaje: parsed.descuentoPorcentaje != null ? parsed.descuentoPorcentaje : 0,
        oem: parsed.oem || "",
        idempotenciaKey: parsed.idempotenciaKey || null,
      };
    }
  } catch {
    localStorage.removeItem(VENTA_STORAGE_KEY);
  }
  return { carro: [], descuentoPorcentaje: 0, oem: "", idempotenciaKey: null };
}

function roundTotal(amount) {
  const remainder = amount % 1000;
  if (remainder >= 900) return (Math.floor(amount / 1000) + 1) * 1000;
  return Math.floor(amount / 1000) * 1000;
}

export default function VentaPage() {
  usePageTitle("Realizar venta");
  const [oem, setOem] = useState(() => readStoredVenta().oem);
  const [codigoBarra, setCodigoBarra] = useState("");
  const [barraFeedback, setBarraFeedback] = useState("");
  const [productosEncontrados, setProductosEncontrados] = useState([]);
  const [hayMasProductos, setHayMasProductos] = useState(false);
  const [carro, setCarro] = useState(() => readStoredVenta().carro);
  const [error, setError] = useState("");
  const [showConfirmVenta, setShowConfirmVenta] = useState(false);
  const [confirmMode, setConfirmMode] = useState("VE");
  const [clienteNombre, setClienteNombre] = useState("");
  const [clienteRut, setClienteRut] = useState("");
  const [ocultarTotales, setOcultarTotales] = useState(false);
  const [medioPago, setMedioPago] = useState("");
  const [documentoFiscal, setDocumentoFiscal] = useState("");
  const [esMixto, setEsMixto] = useState(false);
  const [pagosMixtos, setPagosMixtos] = useState({ EF: 0, TJ: 0, TR: 0, CH: 0 });
  const [showVentaSuccess, setShowVentaSuccess] = useState(false);
  const [showPreview, setShowPreview] = useState(false);
  const [lastDocumento, setLastDocumento] = useState(null);
  const [showUbicacionDialog, setShowUbicacionDialog] = useState(false);
  const [ubicacionItems, setUbicacionItems] = useState([]);
  const [selectedUbicaciones, setSelectedUbicaciones] = useState({});
  const [ubicacionError, setUbicacionError] = useState("");
  const [descuentoPorcentaje, setDescuentoPorcentaje] = useState(() => readStoredVenta().descuentoPorcentaje);
  const barraRef = useRef(null);
  const processingRef = useRef(false);
  const savingRef = useRef(false);
  const [isSaving, setIsSaving] = useState(false);
  const idempotenciaRef = useRef(readStoredVenta().idempotenciaKey || null);
  const [isOffline, setIsOffline] = useState(() => (typeof navigator !== "undefined" ? !navigator.onLine : false));
  const [retryInfo, setRetryInfo] = useState(null);
  const [pendienteVerificacion, setPendienteVerificacion] = useState(null);
  const [verificando, setVerificando] = useState(false);
  const deducirRef = useRef(false);
  const [isDeducing, setIsDeducing] = useState(false);
  const [mostrarSinStock, setMostrarSinStock] = useState(false);
  const [quickStockProducto, setQuickStockProducto] = useState(null);
  const [quickPrecioCostoProducto, setQuickPrecioCostoProducto] = useState(null);
  const [preciosModificados, setPreciosModificados] = useState({});
  const oemRequestRef = useRef(0);
  const [maximoDescuento, setMaximoDescuento] = useState(null);
  const actualizarLimite = useCallback(async () => {
    try {
      const me = await apiRequest("/auth/me/");
      setMaximoDescuento(me.descuento_maximo_porcentaje ?? 0);
    } catch {
      setMaximoDescuento(null);
    }
  }, []);

  useEffect(() => {
    void Promise.resolve().then(actualizarLimite);
    window.addEventListener("focus", actualizarLimite);
    window.addEventListener("online", actualizarLimite);
    return () => {
      window.removeEventListener("focus", actualizarLimite);
      window.removeEventListener("online", actualizarLimite);
    };
  }, [actualizarLimite]);

  const descuentoExcedido = maximoDescuento !== null && descuentoPorcentaje > maximoDescuento;
  const descuentoBloqueado = maximoDescuento === null || descuentoExcedido;
  const taxPercent = getTaxPercent();
  const esGerente = isGerente(getUser());

  useEffect(() => {
    fetchStoreConfig();
  }, []);
  const factor = 1 + taxPercent / 100;
  const netoFromBruto = (monto) => Math.round(Number(monto || 0) / factor);
  const subtotalCarro = carro.reduce((sum, item) => sum + item.precio * item.cantidad, 0);
  const discount = descuentoPorcentaje > 0 ? descuentoPorcentaje : 0;
  const discountedTotal = Math.round(subtotalCarro * (1 - discount / 100));
  const totalConDescuento = discount > 0 ? roundTotal(discountedTotal) : subtotalCarro;

  const [searchParams, setSearchParams] = useSearchParams();
  const cotizacionParam = searchParams.get("cotizacion");
  const cotizacionOrigenId = cotizacionParam ? parseInt(cotizacionParam) : null;

  const totalPagosMixtos = Object.values(pagosMixtos).reduce((a, b) => a + (Number(b) || 0), 0);
  const diferenciaPagos = totalConDescuento - totalPagosMixtos;
  const pagosValidos = !esMixto || diferenciaPagos === 0;
  const medioPagoResuelto = esMixto || medioPago !== "";
  const documentoResuelto = documentoFiscal !== "";
  const conflictoSeleccion = confirmMode === "VE" && (!medioPagoResuelto || !documentoResuelto);

  useEffect(() => {
    if (!cotizacionOrigenId) return;
    let cancelled = false;

    (async () => {
      try {
        const cot = await apiRequest(`/ventas/${cotizacionOrigenId}/`);
        if (cancelled) return;
        const items = (cot.detalles || []).map((d) => {
          const precioCotizado = Math.round(d.subtotal / d.cantidad);
          const stockActual = d.producto_stock_actual ?? 0;
          const precioActual = d.producto_precio_actual ?? precioCotizado;
          return {
            producto_id: d.producto,
            codigo_producto: d.codigo_producto,
            oem: d.producto_oem || "",
            nombre: d.producto_nombre,
            marca: d.producto_marca || "",
            precio: precioCotizado,
            cantidad: d.cantidad,
            stock_actual: stockActual,
            precio_actual_producto: precioActual,
            producto_eliminado: Boolean(d.producto_eliminado),
            desde_cotizacion: true,
          };
        });
        if (items.length > 0) {
          setCarro(items);
          setDescuentoPorcentaje(cot.descuento_porcentaje ?? 0);
        }
      } catch (err) {
        setError("No se pudo cargar la cotización: " + (err.message || "error desconocido"));
      }
    })();

    return () => { cancelled = true; };
  }, [cotizacionOrigenId]);

  useEffect(() => {
    if (carro.length > 0 || descuentoPorcentaje > 0 || oem) {
      localStorage.setItem(VENTA_STORAGE_KEY, JSON.stringify({
        carro,
        descuentoPorcentaje,
        oem,
        idempotenciaKey: idempotenciaRef.current || null,
      }));
    } else {
      localStorage.removeItem(VENTA_STORAGE_KEY);
    }
  }, [carro, descuentoPorcentaje, oem]);

  useEffect(() => {
    const irOnline = () => setIsOffline(false);
    const irOffline = () => setIsOffline(true);
    window.addEventListener("online", irOnline);
    window.addEventListener("offline", irOffline);
    return () => {
      window.removeEventListener("online", irOnline);
      window.removeEventListener("offline", irOffline);
    };
  }, []);

  const buscarProducto = useCallback(async (texto) => {
    if (!texto.trim()) {
      setProductosEncontrados([]);
      setHayMasProductos(false);
      setError("");
      return;
    }
    const requestId = ++oemRequestRef.current;
    try {
      const result = await apiRequest(`/productos/?texto=${encodeURIComponent(texto)}&sin_stock=${mostrarSinStock}`);
      if (requestId !== oemRequestRef.current) return;
      const productos = Array.isArray(result) ? result : result.results || [];
      setHayMasProductos(!Array.isArray(result) && result.count > productos.length);
      if (productos.length === 0) {
        setError("Producto no encontrado");
        setProductosEncontrados([]);
      } else {
        setProductosEncontrados(productos);
        setError("");
      }
    } catch (err) {
      if (requestId !== oemRequestRef.current) return;
      setError(err.message);
      setProductosEncontrados([]);
      setHayMasProductos(false);
    }
  }, [mostrarSinStock]);

  const debouncedOem = useDebounce(oem.trim());

  useEffect(() => {
    let cancelled = false;
    Promise.resolve().then(() => {
      if (!cancelled) buscarProducto(debouncedOem);
    });
    return () => { cancelled = true; };
  }, [debouncedOem, buscarProducto]);

  async function escanearCodigoBarra() {
    const codigo = codigoBarra.trim();
    if (!codigo || processingRef.current) return;
    processingRef.current = true;
    setCodigoBarra("");
    try {
      const result = await apiRequest(`/productos/por-codigo/?codigo=${encodeURIComponent(codigo)}`);
      if (!result.encontrado) {
        setBarraFeedback("error");
        setTimeout(() => setBarraFeedback(""), 1500);
        processingRef.current = false;
        return;
      }
      setBarraFeedback("success");
      setTimeout(() => setBarraFeedback(""), 600);

      const p = result.producto;
      const existing = carro.find((x) => x.producto_id === p.producto_id);
      if (existing) {
        if (existing.cantidad >= p.stock_actual) {
          setError(`No puedes agregar más de ${p.stock_actual} unidades para ${p.nombre}`);
          processingRef.current = false;
          return;
        }
        setCarro((prev) =>
          prev.map((x) => (x.producto_id === p.producto_id ? { ...x, cantidad: x.cantidad + 1 } : x))
        );
      } else {
        if ((p.stock_actual || 0) <= 0) {
          setError(`No hay stock disponible para ${p.nombre}`);
          processingRef.current = false;
          return;
        }
        setCarro((prev) => [
          ...prev,
          {
            producto_id: p.producto_id,
            codigo_producto: p.codigo_producto,
            oem: p.oem,
            nombre: p.nombre,
            marca: p.marca || "",
            precio: preciosModificados[p.producto_id]?.precio ?? p.precio,
            cantidad: 1,
            stock_actual: p.stock_actual,
          },
        ]);
      }
      setError("");
      barraRef.current?.focus();
    } catch (err) {
      setError(err.message);
    }
    processingRef.current = false;
  }

  function handleBarraKeyDown(e) {
    if (e.key === "Enter") {
      e.preventDefault();
      escanearCodigoBarra();
    }
  }

  function agregar(producto) {
    if ((producto.stock_actual || 0) <= 0) {
      setError(`No hay stock disponible para ${producto.nombre}`);
      return;
    }

    const existing = carro.find((x) => x.producto_id === producto.producto_id);
    if (existing) {
      if (existing.cantidad >= producto.stock_actual) {
        setError(`No puedes agregar mas de ${producto.stock_actual} unidades para ${producto.nombre}`);
        return;
      }
      setCarro(carro.map((x) => (x.producto_id === producto.producto_id ? { ...x, cantidad: x.cantidad + 1 } : x)));
      setError("");
      return;
    }
    setCarro([
      ...carro,
      {
        producto_id: producto.producto_id,
        codigo_producto: producto.codigo_producto,
        oem: producto.oem,
        nombre: producto.nombre,
        marca: producto.marca || "",
        precio: preciosModificados[producto.producto_id]?.precio ?? producto.precio,
        cantidad: 1,
        stock_actual: producto.stock_actual,
      },
    ]);
    setError("");
  }

  function buildDocumento(tipoDocumento) {
    const ahora = new Date();
    const total = totalConDescuento;
    const config = getStoreConfig();
    return {
      tienda: getStoreName(),
      telefono: config.telefono,
      direccion: config.direccion,
      tipo_documento: tipoDocumento,
      cliente_nombre: clienteNombre.trim(),
      cliente_rut: clienteRut.trim(),
      fecha: ahora.toLocaleString(),
      items: carro.map((item) => ({
        ...item,
        subtotal: item.precio * item.cantidad,
        subtotal_neto: netoFromBruto(item.precio * item.cantidad),
      })),
      total: total,
      total_neto: netoFromBruto(total),
      impuesto: total - netoFromBruto(total),
      descuento_porcentaje: discount,
      subtotal_original: subtotalCarro,
      ocultarTotales: tipoDocumento === "CO" && ocultarTotales,
    };
  }

  function imprimirDocumento(documento) {
    const win = window.open("", "_blank", "width=800,height=600");
    if (!win) return;

    const esCotizacion = documento.tipo_documento === "CO";

    const rows = documento.items.map((item) => {
      const desc = esCotizacion
        ? `${item.marca ? item.marca + " - " : ""}${item.nombre}`
        : `${item.codigo_producto} - ${item.marca ? item.marca + " - " : ""}${item.nombre}`;
      return `
        <tr>
          <td style="padding: 3px 2px; text-align: left; vertical-align: top;">${item.cantidad}</td>
          <td style="padding: 3px 2px; text-align: left; vertical-align: top;">${desc}</td>
          <td style="padding: 3px 2px; text-align: right; vertical-align: top; white-space: nowrap;">$${item.precio}</td>
          <td style="padding: 3px 2px; text-align: right; vertical-align: top; white-space: nowrap;">$${item.subtotal}</td>
        </tr>
      `;
    }).join("");

    win.document.write(`
      <html>
        <head>
          <meta charset="utf-8" />
          <title>${esCotizacion ? "COTIZACION" : "COMPROBANTE DE VENTA"}</title>
          <style>
            @page { size: letter; margin: 12mm; }
            body {
              font-family: "JetBrains Mono", monospace;
              margin: 0;
              padding: 1.25rem;
              font-size: 0.8rem;
              line-height: 1.5;
              color: #1a1a1a;
              background: #faf9f6;
            }
            h1 { margin: 0 0 4px; text-align: center; font-size: 1rem; }
            .subtitle { text-align: center; margin: 0 0 4px; }
            .address { text-align: center; font-size: 0.7rem; color: #666; margin: 0 0 4px; }
            .doc-number { text-align: center; font-size: 0.75rem; color: #666; margin-bottom: 4px; }
            .date { text-align: center; font-size: 0.75rem; color: #666; margin-bottom: 8px; }
            hr { border: none; border-top: 1px dashed #999; margin: 8px 0; }
            .totals-row { display: flex; justify-content: space-between; }
            .disclaimer { text-align: center; color: #999; font-size: 0.7rem; margin-top: 8px; }
            .bold { font-weight: bold; }
          </style>
        </head>
        <body>
          <h1>${documento.tienda}</h1>
          ${documento.direccion ? `<p class="address">${documento.direccion}</p>` : ""}
          ${documento.telefono ? `<p class="address">${documento.telefono}</p>` : ""}
          <p class="subtitle">${esCotizacion ? "COTIZACION" : "COMPROBANTE DE VENTA"}</p>
          <p class="doc-number">#${documento.ventaId}</p>
          <p class="date">${documento.fecha}</p>
          ${documento.cliente_nombre ? `<p>Cliente: ${escapeHtml(documento.cliente_nombre)}</p>` : ""}
          ${documento.cliente_rut ? `<p>RUT: ${escapeHtml(documento.cliente_rut)}</p>` : ""}
          <hr />
          <table style="width: 100%; border-collapse: collapse; margin: 8px 0; font-size: 0.8rem;">
            <thead>
              <tr style="border-bottom: 1px dashed #999;">
                <th style="padding: 3px 2px; text-align: left; width: 10%;">Cant.</th>
                <th style="padding: 3px 2px; text-align: left;">Descripción</th>
                <th style="padding: 3px 2px; text-align: right; width: 22%;">P. Unit.</th>
                <th style="padding: 3px 2px; text-align: right; width: 22%;">Total</th>
              </tr>
            </thead>
            <tbody>
              ${rows}
            </tbody>
          </table>
          ${documento.ocultarTotales ? "" : `
          <hr />
          <div class="totals-row"><span>Subtotal</span><span>$${documento.subtotal_original}</span></div>
          ${documento.descuento_porcentaje > 0 ? `<div class="totals-row"><span>Descuento (${documento.descuento_porcentaje}%)</span><span>-$${documento.subtotal_original - documento.total}</span></div>` : ""}
          <div class="totals-row"><span>Neto</span><span>$${documento.total_neto}</span></div>
          <div class="totals-row"><span>Impuesto</span><span>$${documento.impuesto}</span></div>
          <div class="totals-row"><span class="bold">Total</span><span class="bold">$${documento.total}</span></div>
          `}
          ${esCotizacion ? `<p class="disclaimer">Cotización válida hasta agotar stock</p>` : ""}
          <p class="disclaimer">Documento carece de validez legal</p>
        </body>
      </html>
    `);
    win.document.close();
    win.focus();
    win.print();
  }

  async function checkUbicaciones(ventaId) {
    try {
      const result = await apiRequest(`/ventas/${ventaId}/ubicaciones-para-deducir/`);
      if (result.length > 0) {
        setUbicacionItems(result);
        const defaults = {};
        result.forEach((item) => {
          defaults[item.producto_id] = item.ubicaciones[0]?.id || null;
        });
        setSelectedUbicaciones(defaults);
        setUbicacionError("");
        setShowUbicacionDialog(true);
      } else {
        await apiRequest(`/ventas/${ventaId}/deducir-stock/`, {
          method: "POST",
          body: { deducciones: [] },
        });
      }
    } catch (err) {
      console.error("Error checking ubicaciones:", err);
    }
  }

  async function handleDeducirStock() {
    if (!lastDocumento || deducirRef.current) return;
    deducirRef.current = true;
    setIsDeducing(true);
    try {
      const deducciones = ubicacionItems.map((item) => ({
        producto_id: item.producto_id,
        ubicacion_id: selectedUbicaciones[item.producto_id],
        cantidad: item.cantidad_vendida,
      }));
      await apiRequest(`/ventas/${lastDocumento.ventaId}/deducir-stock/`, {
        method: "POST",
        body: { deducciones },
      });
      setShowUbicacionDialog(false);
    } catch (err) {
      setUbicacionError(err.message);
    } finally {
      deducirRef.current = false;
      setIsDeducing(false);
    }
  }

  function limpiarVenta() {
    setCarro([]);
    setDescuentoPorcentaje(0);
    setOem("");
    setProductosEncontrados([]);
    setHayMasProductos(false);
    setError("");
    setCodigoBarra("");
    idempotenciaRef.current = null;
    localStorage.removeItem(VENTA_STORAGE_KEY);
    if (cotizacionOrigenId) {
      setSearchParams((prev) => { prev.delete("cotizacion"); return prev; }, { replace: true });
    }
  }

  function onVentaRegistrada(result, tipoDocumento) {
    fetchStoreConfig();
    const documento = buildDocumento(tipoDocumento);
    setLastDocumento({ ...documento, ventaId: result.id, estado: result.estado_display, tipoDisplay: result.tipo_documento_display });
    setCarro([]);
    setDescuentoPorcentaje(0);
    setOem("");
    setProductosEncontrados([]);
    setHayMasProductos(false);
    localStorage.removeItem(VENTA_STORAGE_KEY);
    idempotenciaRef.current = null;
    setShowConfirmVenta(false);
    setClienteNombre("");
    setClienteRut("");
    setOcultarTotales(false);
    setMedioPago("");
    setDocumentoFiscal("");
    setEsMixto(false);
    setPagosMixtos({ EF: 0, TJ: 0, TR: 0, CH: 0 });
    setPendienteVerificacion(null);
    setShowPreview(true);
    setShowVentaSuccess(true);
    if (cotizacionOrigenId) {
      setSearchParams((prev) => { prev.delete("cotizacion"); return prev; }, { replace: true });
    }
    setTimeout(() => setShowVentaSuccess(false), 1300);
  }

  async function guardar(tipoDocumento = "VE") {
    if (descuentoBloqueado) return;
    if (savingRef.current) return;
    savingRef.current = true;
    setIsSaving(true);
    setRetryInfo(null);
    setPendienteVerificacion(null);
    if (!idempotenciaRef.current) {
      idempotenciaRef.current = generarClaveIdempotencia();
    }
    const clave = idempotenciaRef.current;
    localStorage.setItem(VENTA_STORAGE_KEY, JSON.stringify({
      carro,
      descuentoPorcentaje,
      oem,
      idempotenciaKey: clave,
    }));
    try {
      const subtotal = subtotalCarro;
      const discounted = Math.round(subtotal * (1 - discount / 100));
      const total = discount > 0 ? roundTotal(discounted) : subtotal;
      const pagos = esMixto
        ? Object.entries(pagosMixtos)
            .filter(([, monto]) => Number(monto) > 0)
            .map(([metodo_pago, monto]) => ({ metodo_pago, monto: Number(monto) }))
        : [{ metodo_pago: medioPago, monto: total }];
      const body = {
        total,
        descuento_porcentaje: discount,
        monto_subtotal: subtotal,
        tipo_documento: tipoDocumento,
        productos: carro.map((item) => ({ producto_id: item.producto_id, cantidad: item.cantidad, precio: item.precio * item.cantidad })),
        idempotencia_key: clave,
        ...(tipoDocumento === "VE" ? { pagos, documento: documentoFiscal } : {}),
        ...(clienteNombre.trim() ? { cliente_nombre: clienteNombre.trim() } : {}),
        ...(clienteRut.trim() ? { cliente_rut: clienteRut.trim() } : {}),
        ...(cotizacionOrigenId && tipoDocumento === "VE" ? { venta_origen: cotizacionOrigenId } : {}),
      };

      const maxIntentos = 4;
      let ultimoError = null;

      for (let intento = 1; intento <= maxIntentos; intento++) {
        try {
          await apiRequest("/ventas/validar-stock/", { method: "POST", body: { productos: carro } });
          const result = await apiRequest("/ventas/", { method: "POST", body });
          onVentaRegistrada(result, tipoDocumento);
          return;
        } catch (err) {
          ultimoError = err;
          const esReintentable = err instanceof ApiError && err.retryable;
          if (!esReintentable) throw err;

          let registrada = null;
          try {
            registrada = await apiRequest(`/ventas/por-clave/${clave}/`);
          } catch {
            // no se pudo verificar; se reintenta igual (la idempotencia respalda)
          }
          if (registrada) {
            onVentaRegistrada(registrada, tipoDocumento);
            return;
          }

          if (intento < maxIntentos) {
            setRetryInfo({ intento, total: maxIntentos - 1 });
            await new Promise((r) => setTimeout(r, ESPERAS_REINTENTO[intento - 1]));
          }
        }
      }

      throw ultimoError || new ApiError("No se pudo guardar la venta.", { retryable: true });
    } catch (err) {
      setError(err.message);
      actualizarLimite();
      if (err instanceof ApiError && err.retryable) {
        setPendienteVerificacion({ clave, tipo: tipoDocumento });
      }
    } finally {
      savingRef.current = false;
      setIsSaving(false);
      setRetryInfo(null);
    }
  }

  async function verificarVentaPendiente() {
    if (!pendienteVerificacion || verificando) return;
    setVerificando(true);
    try {
      const result = await apiRequest(`/ventas/por-clave/${pendienteVerificacion.clave}/`);
      onVentaRegistrada(result, pendienteVerificacion.tipo);
    } catch (err) {
      if (err instanceof ApiError && err.status === 404) {
        setError("La venta no se registró en el servidor. Revisa la conexión y reintenta guardar.");
        setPendienteVerificacion(null);
      } else {
        setError(err.message || "No se pudo verificar la venta. Intenta de nuevo.");
      }
    } finally {
      setVerificando(false);
    }
  }

  async function cerrarComprobante() {
    setShowPreview(false);
    if (lastDocumento && lastDocumento.tipo_documento === "VE") {
      await checkUbicaciones(lastDocumento.ventaId);
    }
  }

  return (
    <>
      {isOffline && (
        <div className="alert alert-warning" role="status">
          Sin conexión: la venta se reintentará automáticamente cuando vuelva la señal. El carrito queda guardado.
        </div>
      )}
      {retryInfo && (
        <div className="alert alert-info" role="status">
          Reintentando venta… (intento {retryInfo.intento} de {retryInfo.total}). No cierres esta página.
        </div>
      )}
      {pendienteVerificacion && !isSaving && (
        <div className="alert alert-warning venta-banner-flex">
          <span>No pudimos confirmar la venta. Puede que se haya registrado sin respuesta.</span>
          <button className="btn btn-sm btn-primary" onClick={verificarVentaPendiente} disabled={verificando}>
            {verificando ? "Verificando…" : "Verificar venta"}
          </button>
        </div>
      )}
      {error && (
        <div className="alert alert-danger venta-banner-flex">
          <span>{error}</span>
          <button className="btn btn-sm btn-outline" onClick={() => setError("")} style={{ border: "none", fontSize: "1.2rem", lineHeight: 1, padding: "0 0.25rem" }}>
            ×
          </button>
        </div>
      )}
      {cotizacionOrigenId && (
        <div className="alert alert-info venta-banner-flex">
          <span>Convirtiendo cotización <strong>#{cotizacionOrigenId}</strong> a venta — los productos se han cargado en el carrito.</span>
          <button className="btn btn-sm btn-outline" onClick={() => {
            setSearchParams((prev) => { prev.delete("cotizacion"); return prev; }, { replace: true });
            setCarro([]);
          }}>Cancelar</button>
        </div>
      )}
      <PageCard title="Buscar producto">
        <div className="row mb-3">
          <div className="col-md-5">
            <input
              ref={barraRef}
              className={`form-control ${barraFeedback === "success" ? "is-valid" : barraFeedback === "error" ? "is-invalid" : ""}`}
              placeholder="Lector código de barra"
              value={codigoBarra}
              onChange={(e) => { setCodigoBarra(e.target.value); setBarraFeedback(""); }}
              onKeyDown={handleBarraKeyDown}
            />
          </div>
        </div>
        <div className="row">
          <div className="col-md-5">
            <div style={{ position: "relative" }}>
              <input
                className="form-control"
                placeholder="Ingrese código OEM"
                value={oem}
                onChange={(e) => setOem(e.target.value)}
                style={{ paddingRight: "2rem" }}
              />
              {oem && (
                <button
                  type="button"
                  className="btn btn-sm"
                  onClick={() => { setOem(""); setProductosEncontrados([]); setHayMasProductos(false); setError(""); }}
                  style={{
                    position: "absolute",
                    right: 4,
                    top: "50%",
                    transform: "translateY(-50%)",
                    background: "none",
                    border: "none",
                    fontSize: "1.1rem",
                    lineHeight: 1,
                    padding: "0.15rem 0.4rem",
                    color: "var(--text-muted)",
                    cursor: "pointer",
                  }}
                  title="Limpiar búsqueda"
                >
                  &times;
                </button>
              )}
            </div>
          </div>
          <div className="col-md-3" style={{ display: "flex", alignItems: "flex-end" }}>
            <button className="btn btn-primary" onClick={() => buscarProducto(oem)}>Buscar</button>
          </div>
        </div>
        <div className="mt-2">
          <label className="checkbox-custom">
            <input
              type="checkbox"
              checked={mostrarSinStock}
              onChange={(e) => setMostrarSinStock(e.target.checked)}
            />
            <span className="checkbox-custom__mark" />
            <span className="checkbox-custom__label">Buscar productos sin stock</span>
          </label>
        </div>
        {productosEncontrados.length > 0 && (
          <div className="mt-4">
            {hayMasProductos && (
              <div className="alert alert-info mb-2">
                Se encontraron más de 50 productos. Refine la búsqueda para ver el resto.
              </div>
            )}
            <div className="table-responsive">
              <table className="table table-sm table-bordered table-mobile-cards">
                <thead>
                  <tr>
                    <th style={{ width: "1px" }}>Código</th>
                    <th style={{ width: "1px" }}>OEM</th>
                    <th>Nombre</th>
                    <th>Marca</th>
                    <th>Descripción</th>
                    <th style={{ width: "1px" }}>Stock</th>
                    <th style={{ width: "1px" }}>Última fecha de llegada</th>
                    <th style={{ width: "1px" }}>Precio</th>
                    {esGerente && <th style={{ width: "1px" }}>Precio costo</th>}
                    <th style={{ width: "1px" }}></th>
                  </tr>
                </thead>
                <tbody>
                  {productosEncontrados.map((p) => (
                    <tr key={p.producto_id}>
                      <td className="text-nowrap" data-label="Código">{p.codigo_producto}</td>
                      <td className="text-nowrap" data-label="OEM">{p.oem}</td>
                      <td data-label="Nombre" data-cell="primary">{p.nombre}</td>
                      <td data-label="Marca">{p.marca}</td>
                      <td className="text-truncate hide-mobile" style={{ maxWidth: 200 }} data-label="Descripción">{p.descripcion}</td>
                      <td data-label="Stock">
                        {esGerente ? (
                          <button
                            className="btn btn-link p-0 stock-clickable"
                            onClick={() => setQuickStockProducto(p)}
                            style={{ textDecoration: "none" }}
                          >
                            {(p.ubicaciones_stock || []).length > 0 ? (
                              <span className="stock-hover">
                                {p.stock_actual}
                                <span className="stock-popover">
                                  {(p.ubicaciones_stock || []).map((u) => (
                                    <div key={u.nombre} className="popover-row">
                                      <span>{u.nombre}</span>
                                      <strong>{u.cantidad}</strong>
                                    </div>
                                  ))}
                                </span>
                              </span>
                            ) : (
                              p.stock_actual
                            )}
                          </button>
                        ) : (
                          <>
                            {(p.ubicaciones_stock || []).length > 0 ? (
                              <span className="stock-hover">
                                {p.stock_actual}
                                <span className="stock-popover">
                                  {(p.ubicaciones_stock || []).map((u) => (
                                    <div key={u.nombre} className="popover-row">
                                      <span>{u.nombre}</span>
                                      <strong>{u.cantidad}</strong>
                                    </div>
                                  ))}
                                </span>
                              </span>
                            ) : (
                              p.stock_actual
                            )}
                          </>
                        )}
                      </td>
                      <td className="text-nowrap hide-mobile" data-label="Última llegada">{p.ultima_fecha_llegada || "—"}</td>
                      <td data-label="Precio">
                        {preciosModificados[p.producto_id] ? (
                          <span
                            style={{ color: "var(--accent)", fontWeight: 700 }}
                            title="Precio modificado temporalmente"
                          >
                            ${preciosModificados[p.producto_id].precio}
                          </span>
                        ) : (
                          <>${p.precio}</>
                        )}
                        {preciosModificados[p.producto_id] && (
                          <span style={{ color: "var(--accent)", fontWeight: 700, fontSize: "0.8rem" }}>*</span>
                        )}
                      </td>
                      {esGerente && (
                        <td data-label="Precio costo">
                          <button
                            className="btn btn-link p-0"
                            onClick={() => setQuickPrecioCostoProducto(p)}
                            style={{ textDecoration: "none" }}
                          >
                            {preciosModificados[p.producto_id] ? (
                              <span style={{ color: "var(--accent)", fontWeight: 700 }}>
                                ${preciosModificados[p.producto_id].precioCosto}
                              </span>
                            ) : (
                              <>${p.precio_costo != null ? p.precio_costo : "—"}</>
                            )}
                          </button>
                        </td>
                      )}
                      <td data-cell="actions">
                        <button
                          className="btn btn-sm btn-success"
                          onClick={() => agregar(p)}
                          disabled={(p.stock_actual || 0) <= 0}
                        >
                          Agregar
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        )}
      </PageCard>
      <PageCard title="Carrito">
        {(() => {
          const alertasStock = carro.filter(
            (i) => i.producto_eliminado || (i.stock_actual ?? 0) <= 0 || i.cantidad > (i.stock_actual ?? 0)
          );
          const alertasPrecio = carro.filter(
            (i) => i.desde_cotizacion && i.precio_actual_producto != null && i.precio !== i.precio_actual_producto
          );
          return (
            <>
              {alertasStock.length > 0 && (
                <div className="alert alert-danger mb-3" role="alert">
                  <strong>Atención de stock en el carrito:</strong>
                  <ul className="mb-0 mt-1" style={{ paddingLeft: "1.25rem" }}>
                    {alertasStock.map((i) => (
                      <li key={i.producto_id}>
                        <strong>{i.nombre}</strong> ({i.codigo_producto}):{" "}
                        {i.producto_eliminado
                          ? "producto eliminado del catálogo."
                          : (i.stock_actual ?? 0) <= 0
                            ? "sin stock disponible."
                            : `stock insuficiente (en carrito: ${i.cantidad}, disponible: ${i.stock_actual}).`}
                      </li>
                    ))}
                  </ul>
                </div>
              )}
              {alertasPrecio.length > 0 && (
                <div className="alert alert-warning mb-3" role="alert" style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: "1rem", flexWrap: "wrap" }}>
                  <div>
                    <strong>Cambio de precio desde la cotización:</strong>
                    <ul className="mb-0 mt-1" style={{ paddingLeft: "1.25rem" }}>
                      {alertasPrecio.map((i) => (
                        <li key={i.producto_id}>
                          <strong>{i.nombre}</strong> ({i.codigo_producto}): cotizado{" "}
                          <strong>${i.precio.toLocaleString("es-CL")}</strong> → precio vigente{" "}
                          <strong>${i.precio_actual_producto.toLocaleString("es-CL")}</strong>
                        </li>
                      ))}
                    </ul>
                  </div>
                  <button
                    type="button"
                    className="btn btn-sm btn-warning"
                    onClick={() =>
                      setCarro((prev) =>
                        prev.map((item) =>
                          item.desde_cotizacion && item.precio_actual_producto != null
                            ? { ...item, precio: item.precio_actual_producto }
                            : item
                        )
                      )
                    }
                  >
                    Actualizar precios vigentes
                  </button>
                </div>
              )}
            </>
          );
        })()}
        <div className="table-responsive">
          <table className="table table-sm table-bordered table-mobile-cards">
            <thead>
              <tr>
                <th style={{ width: "1px" }}>Código</th>
                <th style={{ width: "1px" }}>OEM</th>
                <th>Nombre</th>
                <th style={{ width: "1px" }}>Marca</th>
                <th style={{ width: "1px" }}>Cantidad</th>
                <th style={{ width: "1px" }}>Subtotal neto</th>
                <th style={{ width: "1px" }}>Subtotal</th>
                <th style={{ width: "1px" }}></th>
              </tr>
            </thead>
            <tbody>
              {carro.map((i) => {
                const sinStock = i.producto_eliminado || (i.stock_actual ?? 0) <= 0;
                const stockInsuficiente = !sinStock && i.cantidad > (i.stock_actual ?? 0);
                const precioCambio = i.desde_cotizacion && i.precio_actual_producto != null && i.precio !== i.precio_actual_producto;
                return (
                <tr key={i.producto_id}>
                  <td className="text-nowrap" data-label="Código">{i.codigo_producto}</td>
                  <td className="text-nowrap hide-mobile" data-label="OEM">{i.oem}</td>
                  <td data-label="Nombre" data-cell="primary">
                    <div>{i.nombre}</div>
                    {(sinStock || stockInsuficiente || precioCambio) && (
                      <div className="mt-1" style={{ display: "flex", flexWrap: "wrap", gap: "0.35rem", alignItems: "center" }}>
                        {i.producto_eliminado ? (
                          <span className="badge badge-danger">Producto eliminado</span>
                        ) : sinStock ? (
                          <span className="badge badge-danger">Sin stock</span>
                        ) : stockInsuficiente ? (
                          <span className="badge badge-danger">Stock insuficiente (disp: {i.stock_actual})</span>
                        ) : null}
                        {precioCambio && (
                          <>
                            <span className="badge badge-warning">
                              Precio vigente: ${i.precio_actual_producto.toLocaleString("es-CL")}
                            </span>
                            <button
                              type="button"
                              className="btn btn-link btn-sm p-0"
                              style={{ fontSize: "0.8rem" }}
                              onClick={() =>
                                setCarro((prev) =>
                                  prev.map((x) =>
                                    x.producto_id === i.producto_id
                                      ? { ...x, precio: i.precio_actual_producto }
                                      : x
                                  )
                                )
                              }
                            >
                              Usar vigente
                            </button>
                          </>
                        )}
                      </div>
                    )}
                  </td>
                  <td className="text-nowrap" data-label="Marca">{i.marca}</td>
                  <td data-label="Cantidad">
                    <StepperInput
                      value={i.cantidad}
                      onChange={(val) => {
                        setCarro((prev) => {
                          const idx = prev.findIndex((x) => x.producto_id === i.producto_id);
                          if (idx === -1 || prev[idx].cantidad === val) return prev;
                          const next = [...prev];
                          next[idx] = { ...next[idx], cantidad: val };
                          return next;
                        });
                        setError("");
                      }}
                      min={1}
                      max={i.stock_actual || 1}
                      inputStyle={{ width: 64, fontSize: "0.9rem" }}
                      decrementLabel={`Disminuir cantidad de ${i.nombre}`}
                      incrementLabel={`Aumentar cantidad de ${i.nombre}`}
                    />
                  </td>
                  <td data-label="Subtotal neto">${netoFromBruto(i.precio * i.cantidad)}</td>
                  <td data-label="Subtotal">${i.precio * i.cantidad}</td>
                  <td data-cell="actions">
                    <button
                      className="btn btn-sm btn-danger"
                      onClick={() => setCarro(carro.filter((x) => x.producto_id !== i.producto_id))}
                    >
                      X
                    </button>
                  </td>
                </tr>
                );
              })}
            </tbody>
          </table>
        </div>
        <div style={{ display: "flex", justifyContent: "flex-end", marginBottom: "1.5rem" }}>
          <div className="venta-totales-box" style={{
            display: "flex",
            flexDirection: "column",
            alignItems: "stretch",
            gap: "0.75rem",
            background: "var(--bg-elevated)",
            border: "1px solid var(--border-default)",
            borderRadius: "var(--radius-lg)",
            padding: "1.25rem 1.5rem",
            width: "100%",
            maxWidth: 400,
            boxShadow: "var(--shadow)",
          }}>
            <div style={{
              display: "flex",
              alignItems: "center",
              justifyContent: "space-between",
              gap: "0.75rem",
            }}>
              <span style={{ fontSize: "0.85rem", color: "var(--text-muted)", fontWeight: 500 }}>Descuento</span>
              <div style={{
                display: "inline-flex",
                alignItems: "center",
                gap: "0.25rem",
                background: discount > 0 ? "var(--accent-soft)" : "var(--bg-input)",
                border: `2px solid ${discount > 0 ? "var(--accent)" : "var(--border-default)"}`,
                borderRadius: "var(--radius)",
                padding: "0.25rem 0.5rem",
                transition: "all var(--transition)",
                boxShadow: discount > 0 ? "0 0 0 3px var(--accent-glow)" : "none",
              }}>
                <StepperInput
                  value={descuentoPorcentaje || 0}
                  onChange={(val) => setDescuentoPorcentaje(val)}
                  min={0}
                  max={maximoDescuento ?? 0}
                  disabled={maximoDescuento === null || (maximoDescuento === 0 && !descuentoExcedido)}
                  active={discount > 0}
                  inputStyle={{
                    width: 52,
                    border: "none",
                    background: "transparent",
                    color: discount > 0 ? "var(--accent)" : "var(--text-primary)",
                    fontSize: "1.35rem",
                    fontWeight: 700,
                    padding: 0,
                  }}
                  decrementLabel="Disminuir descuento"
                  incrementLabel="Aumentar descuento"
                />
                <span style={{
                  fontSize: "0.95rem",
                  fontWeight: 600,
                  color: discount > 0 ? "var(--accent)" : "var(--text-secondary)",
                  userSelect: "none",
                  marginLeft: 2,
                }}>%</span>
              </div>
            </div>

            <div style={{ width: "100%", height: 1, background: "var(--border-default)" }} />

            <div style={{ display: "flex", flexDirection: "column", gap: "0.35rem", width: "100%" }}>
              {discount > 0 && (
                <div style={{
                  display: "flex",
                  justifyContent: "space-between",
                  fontSize: "0.85rem",
                  color: "var(--text-secondary)",
                }}>
                  <span>Subtotal</span>
                  <span style={{ fontFamily: "var(--font-mono)" }}>${subtotalCarro.toLocaleString()}</span>
                </div>
              )}
              {discount > 0 && (
                <div style={{
                  display: "flex",
                  justifyContent: "space-between",
                  fontSize: "0.85rem",
                  color: "var(--danger)",
                }}>
                  <span>Descuento ({discount}%)</span>
                  <span style={{ fontFamily: "var(--font-mono)" }}>-${(subtotalCarro - totalConDescuento).toLocaleString()}</span>
                </div>
              )}
              <div style={{
                display: "flex",
                justifyContent: "space-between",
                fontSize: "0.9rem",
                color: "var(--text-secondary)",
              }}>
                <span>Neto</span>
                <span style={{ fontFamily: "var(--font-mono)" }}>${netoFromBruto(totalConDescuento).toLocaleString()}</span>
              </div>
            </div>

            <div style={{
              display: "flex",
              justifyContent: "space-between",
              alignItems: "baseline",
              width: "100%",
              paddingTop: "0.6rem",
              borderTop: `2px solid ${discount > 0 ? "var(--accent)" : "var(--border-default)"}`,
            }}>
              <span style={{ fontSize: "1.05rem", fontWeight: 600, color: "var(--text-primary)" }}>Total</span>
              <span className="venta-total-valor" style={{
                fontFamily: "var(--font-mono)",
                fontSize: "2.1rem",
                fontWeight: 800,
                color: discount > 0 ? "var(--accent)" : "var(--text-primary)",
                letterSpacing: "-0.02em",
              }}>
                ${totalConDescuento.toLocaleString()}
              </span>
            </div>
          </div>
        </div>
        <div aria-live="polite" className={descuentoBloqueado ? "alert alert-warning" : "text-muted"}>
          {maximoDescuento === null ? "No se pudo verificar tu límite de descuento. Vuelve a intentar antes de guardar." : descuentoExcedido ? `El descuento de ${descuentoPorcentaje}% supera tu máximo de ${maximoDescuento}%. Corrígelo para guardar.` : `Descuento máximo permitido: ${maximoDescuento}%.`}
          {maximoDescuento === null && <button type="button" className="btn btn-sm btn-outline" onClick={actualizarLimite}>Reintentar</button>}
          {descuentoExcedido && <button type="button" className="btn btn-sm btn-outline" onClick={() => setDescuentoPorcentaje(maximoDescuento)}>Aplicar máximo permitido</button>}
        </div>
        <div className="btn-group venta-acciones-bar">
          <button className="btn btn-success" disabled={!carro.length || descuentoBloqueado} onClick={() => { setConfirmMode("VE"); setClienteNombre(""); setClienteRut(""); setMedioPago(""); setDocumentoFiscal(""); setEsMixto(false); setPagosMixtos({ EF: 0, TJ: 0, TR: 0, CH: 0 }); setShowConfirmVenta(true); }}>
            Confirmar venta
          </button>
          <button className="btn btn-outline" disabled={!carro.length || descuentoBloqueado} onClick={() => { setConfirmMode("CO"); setClienteNombre(""); setClienteRut(""); setShowConfirmVenta(true); }}>
            Generar cotización
          </button>
          <button className="btn btn-danger" disabled={!carro.length && !oem} onClick={limpiarVenta}>
            Limpiar venta
          </button>
        </div>
      </PageCard>

      {showConfirmVenta && (
        <div className="modal" role="dialog" aria-modal="true">
          <div className="modal-dialog modal-lg">
            <div className="modal-content">
              <div className="modal-header">
                <h5 className="modal-title">{confirmMode === "CO" ? "Generar cotización" : "Confirmar venta"}</h5>
                <button type="button" className="modal-close" onClick={() => { setShowConfirmVenta(false); setOcultarTotales(false); setEsMixto(false); setPagosMixtos({ EF: 0, TJ: 0, TR: 0, CH: 0 }); }}>
                  &times;
                </button>
              </div>
              <div className="modal-body">
                {descuentoBloqueado && <div className="alert alert-warning" role="alert">{maximoDescuento === null ? "No se pudo verificar tu límite de descuento. Cancela y vuelve a intentar." : `Tu máximo vigente es ${maximoDescuento}%. Cancela y corrige el descuento para guardar.`}</div>}
                {confirmMode === "CO" && (
                  <div className="form-group mb-3">
                    <label htmlFor="cotizacion-cliente-nombre" className="font-weight-bold">Nombre del cliente (opcional):</label>
                    <input
                      type="text"
                      className="form-control"
                      placeholder="Ingrese el nombre del cliente (opcional)"
                      id="cotizacion-cliente-nombre"
                      maxLength={200}
                      value={clienteNombre}
                      onChange={(e) => setClienteNombre(e.target.value)}
                    />
                    <label htmlFor="cotizacion-cliente-rut" className="font-weight-bold mt-2">RUT del cliente (opcional):</label>
                    <input
                      id="cotizacion-cliente-rut"
                      type="text"
                      className="form-control"
                      placeholder="Ej.: 12.345.678-5"
                      maxLength={20}
                      value={clienteRut}
                      onChange={(e) => setClienteRut(e.target.value)}
                    />
                    <label className="checkbox-custom mt-2" style={{ cursor: "pointer" }}>
                      <input
                        type="checkbox"
                        checked={ocultarTotales}
                        onChange={(e) => setOcultarTotales(e.target.checked)}
                      />
                      <span className="checkbox-custom__mark" />
                      <span className="checkbox-custom__label">Ocultar totales en la cotización</span>
                    </label>
                  </div>
                )}
                {confirmMode === "VE" && (
                  <div className="row mb-3">
                    <div className="col-md-6">
                      <label className="font-weight-bold">Documento:</label>
                      <select
                        className="form-control"
                        value={documentoFiscal}
                        onChange={(e) => setDocumentoFiscal(e.target.value)}
                      >
                        <option value="">Seleccione documento...</option>
                        <option value="BO">Boleta</option>
                        <option value="FA">Factura</option>
                        <option value="OT">Otros</option>
                      </select>
                    </div>
                    <div className="col-md-6">
                      <label className="font-weight-bold">Medio de pago:</label>
                      <select
                        className="form-control"
                        value={medioPago}
                        onChange={(e) => setMedioPago(e.target.value)}
                        disabled={esMixto}
                      >
                        <option value="">Seleccione medio de pago...</option>
                        <option value="EF">Efectivo</option>
                        <option value="TJ">Tarjeta</option>
                        <option value="TR">Transferencia</option>
                        <option value="CH">Cheque</option>
                      </select>
                    </div>
                  </div>
                )}
                {conflictoSeleccion && (
                  <div className="alert alert-warning">
                    Debe resolver el conflicto: seleccione el documento y el medio de pago para poder confirmar la venta.
                  </div>
                )}
                {confirmMode === "VE" && (
                  <div className="form-group mb-3">
                    <label className="checkbox-custom" style={{ cursor: "pointer" }}>
                      <input
                        type="checkbox"
                        checked={esMixto}
                        onChange={(e) => setEsMixto(e.target.checked)}
                      />
                      <span className="checkbox-custom__mark" />
                      <span className="checkbox-custom__label">Mixto (pagar con varios medios)</span>
                    </label>
                  </div>
                )}
                {confirmMode === "VE" && esMixto && (
                  <div className="row mb-3">
                    {[
                      ["EF", "Efectivo"],
                      ["TJ", "Tarjeta"],
                      ["TR", "Transferencia"],
                      ["CH", "Cheque"],
                    ].map(([code, label]) => (
                      <div className="col-md-3" key={code}>
                        <label className="font-weight-bold">{label}:</label>
                        <input
                          type="number"
                          className="form-control"
                          min={0}
                          step={1000}
                          value={pagosMixtos[code]}
                          onChange={(e) =>
                            setPagosMixtos((prev) => ({
                              ...prev,
                              [code]: e.target.value === "" ? 0 : Number(e.target.value),
                            }))
                          }
                        />
                      </div>
                    ))}
                    <div className="col-12 mt-2">
                      {diferenciaPagos === 0 ? (
                        <div className="text-success">
                          Suma de pagos: ${totalPagosMixtos.toLocaleString()} — coincide con el total.
                        </div>
                      ) : (
                        <div className="text-danger">
                          Suma de pagos: ${totalPagosMixtos.toLocaleString()} —{" "}
                          {diferenciaPagos > 0 ? "faltan" : "sobran"} ${Math.abs(diferenciaPagos).toLocaleString()}.
                        </div>
                      )}
                    </div>
                  </div>
                )}
                <p className="mb-3 text-secondary">Revise el detalle antes de confirmar:</p>
                <div className="table-responsive">
                  <table className="table table-sm table-bordered">
                    <thead>
                      <tr><th>Código</th><th>OEM</th><th>Nombre</th><th>Marca</th><th>Cantidad</th><th>Subtotal neto</th><th>Subtotal</th></tr>
                    </thead>
                    <tbody>
                      {carro.map((i) => (
                        <tr key={`confirm-${i.producto_id}`}>
                          <td>{i.codigo_producto}</td>
                          <td>{i.oem}</td>
                          <td>{i.nombre}</td>
                          <td>{i.marca}</td>
                          <td>{i.cantidad}</td>
                          <td>${netoFromBruto(i.precio * i.cantidad)}</td>
                          <td>${i.precio * i.cantidad}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
                {!(confirmMode === "CO" && ocultarTotales) && (
                <div style={{ display: "flex", justifyContent: "flex-end", marginTop: "1rem" }}>
                  <div style={{
                    display: "flex",
                    flexDirection: "column",
                    alignItems: "stretch",
                    gap: "0.5rem",
                    background: "var(--bg-elevated)",
                    border: "1px solid var(--border-default)",
                    borderRadius: "var(--radius-lg)",
                    padding: "1rem 1.25rem",
                    width: "100%",
                    boxShadow: "var(--shadow)",
                  }}>
                    {discount > 0 && (
                      <div style={{ display: "flex", justifyContent: "space-between", fontSize: "0.85rem", color: "var(--text-secondary)" }}>
                        <span>Subtotal</span>
                        <span style={{ fontFamily: "var(--font-mono)" }}>${subtotalCarro.toLocaleString()}</span>
                      </div>
                    )}
                    {discount > 0 && (
                      <div style={{ display: "flex", justifyContent: "space-between", fontSize: "0.85rem", color: "var(--danger)" }}>
                        <span>Descuento ({discount}%)</span>
                        <span style={{ fontFamily: "var(--font-mono)" }}>-${(subtotalCarro - totalConDescuento).toLocaleString()}</span>
                      </div>
                    )}
                    <div style={{ display: "flex", justifyContent: "space-between", fontSize: "0.85rem", color: "var(--text-secondary)" }}>
                      <span>Neto</span>
                      <span style={{ fontFamily: "var(--font-mono)" }}>${netoFromBruto(totalConDescuento).toLocaleString()}</span>
                    </div>
                    <div style={{
                      display: "flex",
                      justifyContent: "space-between",
                      alignItems: "baseline",
                      width: "100%",
                      paddingTop: "0.5rem",
                      borderTop: `2px solid ${discount > 0 ? "var(--accent)" : "var(--border-default)"}`,
                    }}>
                      <span style={{ fontSize: "0.95rem", fontWeight: 600, color: "var(--text-primary)" }}>Total</span>
                      <span style={{
                        fontFamily: "var(--font-mono)",
                        fontSize: "1.7rem",
                        fontWeight: 800,
                        color: discount > 0 ? "var(--accent)" : "var(--text-primary)",
                        letterSpacing: "-0.02em",
                      }}>
                        ${totalConDescuento.toLocaleString()}
                      </span>
                    </div>
                  </div>
                </div>
                )}
              </div>
              <div className="modal-footer">
                <button type="button" className="btn btn-secondary" onClick={() => { setShowConfirmVenta(false); setOcultarTotales(false); setEsMixto(false); setPagosMixtos({ EF: 0, TJ: 0, TR: 0, CH: 0 }); }}>Cancelar</button>
                <button type="button" className={`btn ${confirmMode === "CO" ? "btn-outline" : "btn-success"}`} onClick={() => guardar(confirmMode)} title={descuentoBloqueado ? "Revisa el descuento y tu máximo permitido antes de guardar" : undefined} disabled={descuentoBloqueado || isSaving || (confirmMode === "VE" && !pagosValidos) || conflictoSeleccion}>
                  {isSaving ? (retryInfo ? `Reintentando… (${retryInfo.intento}/${retryInfo.total})` : "Guardando...") : confirmMode === "CO" ? "Generar cotización" : "Confirmar y guardar"}
                </button>
              </div>
            </div>
          </div>
        </div>
      )}

      {showPreview && lastDocumento && (
        <div className="modal" role="dialog" aria-modal="true">
          <div className="modal-dialog modal-lg">
            <div className="modal-content">
              <div className="modal-header">
                <h5 className="modal-title">{lastDocumento.tipo_documento === "CO" ? "Cotización" : "Comprobante de venta"}</h5>
                <button type="button" className="modal-close" onClick={cerrarComprobante}>
                  &times;
                </button>
              </div>
              <div className="modal-body">
                <div className="receipt-preview">
                  <h6 className="text-center mb-1" style={{ color: "#1a1a1a", fontFamily: "var(--font-mono)" }}>
                    {lastDocumento.tienda}
                  </h6>
                  {lastDocumento.direccion && (
                    <div className="text-center" style={{ color: "#666", fontSize: "0.7rem" }}>{lastDocumento.direccion}</div>
                  )}
                  {lastDocumento.telefono && (
                    <div className="text-center mb-2" style={{ color: "#666", fontSize: "0.7rem" }}>{lastDocumento.telefono}</div>
                  )}
                  <div className="text-center mb-2" style={{ color: "#1a1a1a" }}>
                    {lastDocumento.tipo_documento === "CO" ? "COTIZACION" : "COMPROBANTE DE VENTA"}
                  </div>
                  <div className="mb-2 text-center" style={{ color: "#666", fontSize: "0.75rem" }}>#{lastDocumento.ventaId}</div>
                  <div className="mb-2 text-center" style={{ color: "#666", fontSize: "0.75rem" }}>{lastDocumento.fecha}</div>
                  {lastDocumento.cliente_nombre && <div>Cliente: {lastDocumento.cliente_nombre}</div>}
                  {lastDocumento.cliente_rut && <div>RUT: {lastDocumento.cliente_rut}</div>}
                  <hr />
                  <div className="table-responsive">
                  <table style={{ width: "100%", borderCollapse: "collapse", margin: "8px 0", fontSize: "0.8rem" }}>
                    <thead>
                      <tr style={{ borderBottom: "1px dashed #999", color: "#1a1a1a" }}>
                        <th style={{ padding: "3px 2px", textAlign: "left", width: "10%" }}>Cant.</th>
                        <th style={{ padding: "3px 2px", textAlign: "left" }}>Descripción</th>
                        <th style={{ padding: "3px 2px", textAlign: "right", width: "22%" }}>P. Unit.</th>
                        <th style={{ padding: "3px 2px", textAlign: "right", width: "22%" }}>Total</th>
                      </tr>
                    </thead>
                    <tbody>
                      {lastDocumento.items.map((item) => {
                        const esCotiz = lastDocumento.tipo_documento === "CO";
                        const desc = esCotiz
                          ? `${item.marca ? item.marca + " - " : ""}${item.nombre}`
                          : `${item.codigo_producto} - ${item.marca ? item.marca + " - " : ""}${item.nombre}`;
                        return (
                          <tr key={`${item.producto_id}-${item.cantidad}`} style={{ color: "#333" }}>
                            <td style={{ padding: "3px 2px", textAlign: "left", verticalAlign: "top" }}>{item.cantidad}</td>
                            <td style={{ padding: "3px 2px", textAlign: "left", verticalAlign: "top" }}>{desc}</td>
                            <td style={{ padding: "3px 2px", textAlign: "right", verticalAlign: "top", whiteSpace: "nowrap" }}>${item.precio}</td>
                            <td style={{ padding: "3px 2px", textAlign: "right", verticalAlign: "top", whiteSpace: "nowrap" }}>${item.subtotal}</td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                  </div>
                  {!lastDocumento.ocultarTotales && (
                  <>
                  <hr />
                  <div className="flex justify-between" style={{ color: "#333" }}><span>Subtotal</span><span>${lastDocumento.subtotal_original}</span></div>
                  {lastDocumento.descuento_porcentaje > 0 && (
                    <div className="flex justify-between" style={{ color: "var(--danger)" }}>
                      <span>Descuento ({lastDocumento.descuento_porcentaje}%)</span>
                      <span>-${lastDocumento.subtotal_original - lastDocumento.total}</span>
                    </div>
                  )}
                  <div className="flex justify-between" style={{ color: "#333" }}><span>Neto</span><span>${lastDocumento.total_neto}</span></div>
                  <div className="flex justify-between" style={{ color: "#333" }}><span>Impuesto</span><span>${lastDocumento.impuesto}</span></div>
                  <div className="flex justify-between font-bold" style={{ color: "#1a1a1a" }}><span>Total</span><span>${lastDocumento.total}</span></div>
                  </>
                  )}
                  {lastDocumento.tipo_documento === "CO" && (
                    <div className="text-center mt-2" style={{ color: "#999", fontSize: "0.7rem" }}>Cotización válida hasta agotar stock</div>
                  )}
                  <div className="text-center mt-2" style={{ color: "#999", fontSize: "0.7rem" }}>Documento carece de validez legal</div>
                </div>
              </div>
              <div className="modal-footer">
                <button type="button" className="btn btn-secondary" onClick={cerrarComprobante}>Cerrar</button>
                <button type="button" className="btn btn-primary" onClick={() => imprimirDocumento(lastDocumento)}>Imprimir</button>
              </div>
            </div>
          </div>
        </div>
      )}

      {showUbicacionDialog && (
        <div className="modal" role="dialog" aria-modal="true">
          <div className="modal-dialog modal-lg">
            <div className="modal-content">
              <div className="modal-header">
                <h5 className="modal-title">Seleccionar ubicación de descuento</h5>
                <button type="button" className="modal-close" onClick={() => setShowUbicacionDialog(false)}>
                  &times;
                </button>
              </div>
              <div className="modal-body">
                <p className="mb-3 text-secondary">Los siguientes productos tienen stock en múltiples ubicaciones. Seleccione de cuál descontar:</p>
                {ubicacionError && <div className="alert alert-danger">{ubicacionError}</div>}
                <div className="table-responsive">
                  <table className="table table-sm table-bordered">
                    <thead>
                      <tr><th>Producto</th><th>Cantidad vendida</th><th>Ubicación</th></tr>
                    </thead>
                    <tbody>
                      {ubicacionItems.map((item) => (
                        <tr key={item.producto_id}>
                          <td>{item.codigo_producto} - {item.nombre}</td>
                          <td>{item.cantidad_vendida}</td>
                          <td>
                            <select
                              className="form-control form-control-sm"
                              value={selectedUbicaciones[item.producto_id] || ""}
                              onChange={(e) => {
                              setSelectedUbicaciones({
                                ...selectedUbicaciones,
                                [item.producto_id]: Number(e.target.value),
                              });
                              setUbicacionError("");
                            }}
                            >
                              {item.ubicaciones.map((u) => (
                                <option key={u.id} value={u.id}>
                                  {u.nombre} (stock: {u.stock})
                                </option>
                              ))}
                            </select>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
              <div className="modal-footer">
                <button type="button" className="btn btn-secondary" onClick={() => setShowUbicacionDialog(false)}>Cancelar</button>
                <button type="button" className="btn btn-success" onClick={handleDeducirStock} disabled={isDeducing}>
                  {isDeducing ? "Deduciendo..." : "Confirmar"}
                </button>
              </div>
            </div>
          </div>
        </div>
      )}

      {showVentaSuccess && (
        <div className="modal" role="dialog" aria-modal="true">
          <div className="modal-dialog" style={{ maxWidth: 420 }}>
            <div className="modal-content">
              <div className="modal-body text-center py-5">
                <div className="text-success mb-3" style={{ fontSize: 36, lineHeight: 1 }}>&#10003;</div>
                <h5 className="mb-0">
                  {lastDocumento?.tipo_documento === "CO" ? "Cotización generada con éxito" : "Venta registrada con éxito"}
                </h5>
              </div>
            </div>
          </div>
        </div>
      )}
      {quickStockProducto && (
        <QuickStockModal
          producto={quickStockProducto}
          onClose={(actualizado) => {
            setQuickStockProducto(null);
            if (actualizado) buscarProducto(debouncedOem);
          }}
        />
      )}
      {quickPrecioCostoProducto && (
        <QuickPrecioCostoModal
          producto={quickPrecioCostoProducto}
          initialPrecioCosto={preciosModificados[quickPrecioCostoProducto.producto_id]?.precioCosto}
          initialMargenUtilidad={preciosModificados[quickPrecioCostoProducto.producto_id]?.margenUtilidad}
          onClose={(result) => {
            setQuickPrecioCostoProducto(null);
            if (result) {
              setPreciosModificados((prev) => ({
                ...prev,
                [quickPrecioCostoProducto.producto_id]: result,
              }));
              if (result.saveProduct) buscarProducto(debouncedOem);
            }
          }}
        />
      )}
    </>
  );
}
