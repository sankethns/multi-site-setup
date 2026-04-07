"""Pydantic configuration models for YAML schema validation."""

from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, Field, model_validator


class InterclusterLif(BaseModel):
    ip: str


class SiteConfig(BaseModel):
    cluster_ip: str
    username: str
    password: str
    svm_name: str
    original_svm_name: Optional[str] = None
    intercluster_lifs: list[InterclusterLif]


class SitesConfig(BaseModel):
    siteA: SiteConfig
    siteB: SiteConfig
    siteC: Optional[SiteConfig] = None


class MediatorConfig(BaseModel):
    ip: str
    username: str
    password: str
    ontap_username: str
    ontap_password: str
    certificate_path: str


class ValidationConfig(BaseModel):
    test_volume_name: str = "test_vol_afd"
    test_cg_name: str = "test_cg_afd"
    afd_policy_name: str = "AutomatedFailOver"


class SetupConfig(BaseModel):
    setup_type: str = Field(pattern=r"^(2-site|3-site)$")
    sites: SitesConfig
    mediator: MediatorConfig
    validation: ValidationConfig = ValidationConfig()

    @model_validator(mode="after")
    def check_three_site_has_c(self) -> "SetupConfig":
        if self.setup_type == "3-site" and self.sites.siteC is None:
            raise ValueError("setup_type is '3-site' but sites.siteC is not defined")
        return self
