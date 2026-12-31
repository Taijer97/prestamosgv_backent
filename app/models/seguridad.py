from datetime import datetime

from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, String, Table
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.models.base import TimestampMixin

rol_permisos = Table(
    "rol_permisos",
    Base.metadata,
    Column("rol_id", ForeignKey("roles.id", ondelete="CASCADE"), primary_key=True),
    Column("permiso_id", ForeignKey("permisos.id", ondelete="CASCADE"), primary_key=True),
)

# Sedes en las que puede trabajar cada usuario (además de su sede principal, `usuarios.sucursal_id`, que también
# figura aquí). Quien tiene el permiso `sucursales.todas` puede trabajar en cualquier sede activa.
usuario_sucursales = Table(
    "usuario_sucursales",
    Base.metadata,
    Column("usuario_id", ForeignKey("usuarios.id", ondelete="CASCADE"), primary_key=True),
    Column("sucursal_id", ForeignKey("sucursales.id", ondelete="CASCADE"), primary_key=True),
)

PERMISO_TODAS_LAS_SEDES = "sucursales.todas"


class Permiso(Base):
    __tablename__ = "permisos"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    codigo: Mapped[str] = mapped_column(String(80), unique=True, nullable=False)
    modulo: Mapped[str] = mapped_column(String(50), index=True, nullable=False)
    accion: Mapped[str] = mapped_column(String(30), nullable=False)
    descripcion: Mapped[str] = mapped_column(String(150), nullable=False)


class Rol(TimestampMixin, Base):
    __tablename__ = "roles"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    nombre: Mapped[str] = mapped_column(String(60), unique=True, nullable=False)
    descripcion: Mapped[str | None] = mapped_column(String(200))
    # Rol de sistema (Administrador): tiene todos los permisos y no se puede editar ni eliminar
    es_sistema: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    # Rol Desarrollador (también de sistema): todos los permisos, incluidos los exclusivos (apartado Desarrollador
    # y auditoría). Solo otro desarrollador puede asignarlo o administrar a sus usuarios.
    es_desarrollador: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    activo: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    permisos: Mapped[list[Permiso]] = relationship(secondary=rol_permisos, lazy="selectin")


class Usuario(TimestampMixin, Base):
    __tablename__ = "usuarios"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    username: Mapped[str] = mapped_column(String(50), unique=True, nullable=False)
    # Se ingresa con DNI + PIN. Puede faltar en usuarios anteriores al cambio: no podrán ingresar hasta que un
    # administrador les asigne DNI y PIN.
    dni: Mapped[str | None] = mapped_column(String(8), unique=True)
    nombre_completo: Mapped[str] = mapped_column(String(150), nullable=False)
    email: Mapped[str | None] = mapped_column(String(120))
    telefono: Mapped[str | None] = mapped_column(String(20))
    # Hash (bcrypt) del PIN de 6 dígitos. La columna conserva su nombre histórico.
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    rol_id: Mapped[int] = mapped_column(ForeignKey("roles.id"), nullable=False)
    sucursal_id: Mapped[int | None] = mapped_column(ForeignKey("sucursales.id"))
    activo: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    debe_cambiar_password: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    ultimo_acceso: Mapped[datetime | None] = mapped_column(DateTime)
    # Cuándo terminó (o saltó) el tutorial de bienvenida; None: se le muestra al ingresar
    tutorial_visto_en: Mapped[datetime | None] = mapped_column(DateTime)
    intentos_fallidos: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    bloqueado_hasta: Mapped[datetime | None] = mapped_column(DateTime)
    # Se incrementa al cambiar contraseña o desactivar: invalida los tokens emitidos antes
    token_version: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    rol: Mapped[Rol] = relationship(lazy="joined")
    sucursal: Mapped["Sucursal | None"] = relationship(lazy="joined")  # noqa: F821
    sedes: Mapped[list["Sucursal"]] = relationship(secondary=usuario_sucursales, lazy="selectin")  # noqa: F821

    # Sede con la que trabaja la petición en curso (la fija core/deps.py según la cabecera X-Sede); no se guarda.
    # None con todas_las_sedes=True es la vista consolidada (solo lectura en los módulos de operación).
    sede_activa_id = None
    todas_las_sedes = False

    @property
    def es_admin(self) -> bool:
        return self.rol.es_sistema

    @property
    def es_desarrollador(self) -> bool:
        return self.rol.es_desarrollador

    def codigos_permiso(self) -> set[str]:
        from app.services.catalogo_permisos import EXCLUSIVOS_DESARROLLADOR, todos_los_codigos

        if not self.rol.activo:
            return set()
        if self.rol.es_desarrollador:
            return todos_los_codigos()
        if self.rol.es_sistema:
            return todos_los_codigos() - EXCLUSIVOS_DESARROLLADOR
        return {p.codigo for p in self.rol.permisos} - EXCLUSIVOS_DESARROLLADOR

    def tiene_permiso(self, codigo: str) -> bool:
        return codigo in self.codigos_permiso()

    def puede_todas_las_sedes(self) -> bool:
        return self.tiene_permiso(PERMISO_TODAS_LAS_SEDES)

    def sedes_con_acceso(self) -> set[int] | None:
        """Sedes donde puede trabajar; None = todas (permiso sucursales.todas)."""
        return None if self.puede_todas_las_sedes() else self.ids_sedes_asignadas()

    def ids_sedes_asignadas(self) -> set[int]:
        """Sedes activas asignadas (la principal incluida)."""
        ids = {s.id for s in self.sedes if s.activa}
        if self.sucursal is not None and self.sucursal.activa:
            ids.add(self.sucursal.id)
        return ids
