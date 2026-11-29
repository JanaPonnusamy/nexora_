-- Platform Hub: the platform HO's (.80) registry of every HO node and every
-- tenant, wherever that tenant is hosted. MediQ connects only to the platform
-- HO; the gateway (modules/platform_hub/gateway.py) uses these rows to route a
-- request to the HO that owns the selected tenant.
--
-- Only the platform HO uses these tables (NEXORA_PLATFORM_MODE=1). Creating
-- them on a tenant HO is harmless -- they simply stay empty.
-- Idempotent: safe to re-run on every backend start.

IF OBJECT_ID('dbo.platform_ho_nodes', 'U') IS NULL
BEGIN
    CREATE TABLE dbo.platform_ho_nodes (
        ho_id UNIQUEIDENTIFIER NOT NULL CONSTRAINT PK_platform_ho_nodes PRIMARY KEY
            CONSTRAINT DF_platform_ho_nodes_id DEFAULT NEWID(),
        ho_code NVARCHAR(40) NOT NULL,
        label NVARCHAR(120) NOT NULL,
        lan_url NVARCHAR(300) NULL,          -- tried first, e.g. http://192.168.10.73:8000
        public_url NVARCHAR(300) NULL,       -- fallback when LAN is unreachable
        is_self BIT NOT NULL CONSTRAINT DF_platform_ho_nodes_self DEFAULT (0),
        is_active BIT NOT NULL CONSTRAINT DF_platform_ho_nodes_active DEFAULT (1),
        notes NVARCHAR(400) NULL,
        updated_by NVARCHAR(100) NULL,
        created_at DATETIME2(0) NOT NULL CONSTRAINT DF_platform_ho_nodes_created DEFAULT SYSUTCDATETIME(),
        updated_at DATETIME2(0) NOT NULL CONSTRAINT DF_platform_ho_nodes_updated DEFAULT SYSUTCDATETIME()
    );
    CREATE UNIQUE INDEX UX_platform_ho_nodes_code ON dbo.platform_ho_nodes(ho_code);
END;

IF OBJECT_ID('dbo.platform_tenant_links', 'U') IS NULL
BEGIN
    CREATE TABLE dbo.platform_tenant_links (
        tenant_id UNIQUEIDENTIFIER NOT NULL CONSTRAINT PK_platform_tenant_links PRIMARY KEY,
        tenant_code NVARCHAR(50) NOT NULL,
        tenant_name NVARCHAR(200) NOT NULL,
        ho_id UNIQUEIDENTIFIER NOT NULL
            CONSTRAINT FK_platform_tenant_links_ho REFERENCES dbo.platform_ho_nodes(ho_id),
        -- The tenant's own database (direct-DB features on the platform HO,
        -- e.g. the Supplier Rate Engine). Password is encrypted (crypto.py)
        -- and never returned by the API.
        db_server NVARCHAR(200) NULL,
        db_database NVARCHAR(200) NULL,
        db_auth_mode NVARCHAR(10) NOT NULL CONSTRAINT DF_platform_tenant_links_auth DEFAULT ('SQL'),
        db_username NVARCHAR(100) NULL,
        db_password_enc NVARCHAR(1000) NULL,
        legacy_db_name NVARCHAR(200) NULL,
        is_active BIT NOT NULL CONSTRAINT DF_platform_tenant_links_active DEFAULT (1),
        notes NVARCHAR(400) NULL,
        updated_by NVARCHAR(100) NULL,
        created_at DATETIME2(0) NOT NULL CONSTRAINT DF_platform_tenant_links_created DEFAULT SYSUTCDATETIME(),
        updated_at DATETIME2(0) NOT NULL CONSTRAINT DF_platform_tenant_links_updated DEFAULT SYSUTCDATETIME()
    );
    CREATE INDEX IX_platform_tenant_links_ho ON dbo.platform_tenant_links(ho_id);
END;
