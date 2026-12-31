"""Emisión electrónica directa a SUNAT (SEE - Del Contribuyente), sin OSE ni proveedores intermedios.

- `certificado`: carga del certificado digital (.pfx) y certificado de prueba para el entorno beta.
- `cifrado`: cifrado de los secretos que se guardan en la base de datos.
- `ubl`: XML UBL 2.1 (factura, boleta, nota de crédito) y documentos de resumen (baja y resumen diario).
- `firma`: firma digital XMLDSig del XML.
- `cliente`: servicio web SOAP de SUNAT (sendBill, sendSummary, getStatus, getStatusCdr) y lectura del CDR.
- `letras`: importe en letras (leyenda 1000).
"""
