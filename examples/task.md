Implementa `parse_duration(s: str) -> int` en `duration.py`.

Convierte una duración como "1h30m", "45s", "2h", "1h2m3s" a segundos.
- Unidades válidas: h, m, s, en ese orden, cada una como máximo una vez.
- Espacios alrededor permitidos; mayúsculas/minúsculas indiferente.
- Cadena vacía, unidades desconocidas, orden incorrecto o números negativos -> ValueError.
