import re

from django.db.models import CharField, Q, TextField, Transform

from .models import StoreConfig

CODE_SEARCH_FIELDS = frozenset({
    "codigo_producto",
    "oem",
    "oem_alternativo",
    "codigo_proveedor",
})


class NormalizedCode(Transform):
    lookup_name = "norm"
    output_field = CharField()

    def as_sql(self, compiler, connection):
        lhs, params = compiler.compile(self.lhs)
        return f"REPLACE(REPLACE({lhs}, ' ', ''), '-', '')", params


CharField.register_lookup(NormalizedCode)
TextField.register_lookup(NormalizedCode)


def product_search_q(texto, prefix=""):
    """Build a case-insensitive OR Q filter over the configured product search fields.

    For code fields (codigo_producto, oem, oem_alternativo, codigo_proveedor),
    also matches ignoring spaces and hyphens so queries like '16 742 109 80' or
    '0249 G2' / '0249G2' match '1674210980' / '0249-G2'.
    """
    fields = StoreConfig.current().effective_product_search_fields()
    compact = re.sub(r"[\s-]+", "", texto)
    use_compact = len(compact) >= 2
    compact_has_digits = use_compact and compact != texto and any(c.isdigit() for c in compact)

    query = Q()
    for field in fields:
        query |= Q(**{f"{prefix}{field}__icontains": texto})
        if use_compact and field in CODE_SEARCH_FIELDS:
            query |= Q(**{f"{prefix}{field}__norm__icontains": compact})
        elif compact_has_digits and field == "nombre":
            query |= Q(**{f"{prefix}{field}__icontains": compact})
    return query
