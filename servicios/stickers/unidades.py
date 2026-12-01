"""Las medidas se calculan y guardan en mm; los textos para el usuario van en cm."""

# Cada lado de una hoja de medida libre: "Otra" y las plantillas personalizadas.
LADO_HOJA_MM = (50, 2000)


def cm(valor_mm: float, decimales: int = 2) -> str:
    return f"{float(valor_mm) / 10:.{decimales}f}"
