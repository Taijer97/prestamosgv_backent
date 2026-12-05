from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.models.base import TimestampMixin


class Cliente(TimestampMixin, Base):
    __tablename__ = "clientes"
    __table_args__ = (UniqueConstraint("tipo_documento", "numero_documento", name="uq_cliente_documento"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tipo_documento: Mapped[str] = mapped_column(String(10), nullable=False)  # DNI|CE|RUC|PASAPORTE
    numero_documento: Mapped[str] = mapped_column(String(15), index=True, nullable=False)

    # Persona natural
    nombres: Mapped[str | None] = mapped_column(String(100))
    apellido_paterno: Mapped[str | None] = mapped_column(String(60))
    apellido_materno: Mapped[str | None] = mapped_column(String(60))
    fecha_nacimiento: Mapped[date | None] = mapped_column(Date)
    sexo: Mapped[str | None] = mapped_column(String(1))  # M|F
    estado_civil: Mapped[str | None] = mapped_column(String(20))
    # Persona jurídica (RUC 20...)
    razon_social: Mapped[str | None] = mapped_column(String(200))

    ocupacion: Mapped[str | None] = mapped_column(String(100))
    centro_trabajo: Mapped[str | None] = mapped_column(String(150))
    ingreso_mensual: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    # Tope de deuda en préstamos (NULL = sin límite)
    limite_credito: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))

    telefono: Mapped[str | None] = mapped_column(String(20))
    telefono_alterno: Mapped[str | None] = mapped_column(String(20))
    email: Mapped[str | None] = mapped_column(String(120))
    direccion: Mapped[str | None] = mapped_column(String(250))
    distrito: Mapped[str | None] = mapped_column(String(80))
    provincia: Mapped[str | None] = mapped_column(String(80))
    departamento: Mapped[str | None] = mapped_column(String(80))
    referencia_direccion: Mapped[str | None] = mapped_column(String(250))

    # Archivos (nombre del archivo dentro de UPLOAD_DIR/clientes)
    foto: Mapped[str | None] = mapped_column(String(255))
    documento_frontal: Mapped[str | None] = mapped_column(String(255))
    documento_reverso: Mapped[str | None] = mapped_column(String(255))
    firma: Mapped[str | None] = mapped_column(String(255))

    # A (excelente) .. E (muy malo); NULL = sin historial. Se calculará con pagos en fases 2-3.
    calificacion: Mapped[str | None] = mapped_column(String(1))
    en_lista_negra: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False, index=True)
    motivo_lista_negra: Mapped[str | None] = mapped_column(String(500))
    fecha_lista_negra: Mapped[datetime | None] = mapped_column(DateTime)

    observaciones: Mapped[str | None] = mapped_column(Text)
    activo: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    sucursal_id: Mapped[int | None] = mapped_column(ForeignKey("sucursales.id"))
    creado_por_id: Mapped[int | None] = mapped_column(ForeignKey("usuarios.id"))

    referencias: Mapped[list["ReferenciaCliente"]] = relationship(
        back_populates="cliente", cascade="all, delete-orphan", lazy="selectin"
    )

    @property
    def nombre_completo(self) -> str:
        if self.tipo_documento == "RUC" and self.razon_social:
            return self.razon_social
        partes = [self.nombres, self.apellido_paterno, self.apellido_materno]
        return " ".join(p for p in partes if p)


class ReferenciaCliente(Base):
    __tablename__ = "cliente_referencias"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    cliente_id: Mapped[int] = mapped_column(ForeignKey("clientes.id", ondelete="CASCADE"), nullable=False)
    nombre: Mapped[str] = mapped_column(String(150), nullable=False)
    parentesco: Mapped[str | None] = mapped_column(String(50))
    telefono: Mapped[str | None] = mapped_column(String(20))
    direccion: Mapped[str | None] = mapped_column(String(250))

    cliente: Mapped[Cliente] = relationship(back_populates="referencias")
