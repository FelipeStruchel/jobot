from __future__ import annotations

import re
import unicodedata

from pydantic import BaseModel, Field


def _slugify(text: str) -> str:
    """Convert text to URL-friendly slug matching Catho's format."""
    text = unicodedata.normalize("NFD", text)
    text = text.encode("ascii", "ignore").decode("ascii")
    text = text.lower()
    text = re.sub(r"[^a-z0-9\s-]", "", text)
    text = re.sub(r"[\s_]+", "-", text.strip())
    text = re.sub(r"-+", "-", text)
    return text


class VagaLocal(BaseModel):
    pais_id: int = Field(alias="paisId")
    pais: str
    estado_id: int = Field(alias="estadoId")
    estado: str
    uf: str
    cidade_id: int = Field(alias="cidadeId")
    cidade: str
    total: int


class Habilidade(BaseModel):
    hab_id: int = Field(alias="habId")
    hab: str
    nivel_id: int = Field(alias="nivelId")
    nivel: str


class Anunciante(BaseModel):
    nome: str
    confidencial: bool


class PpdInfo(BaseModel):
    descricao: str | None = None
    funcao: str | None = None
    aparelho: str | None = None
    inst_adapt: bool = Field(False, alias="instAdapt")
    curso: str | None = None


class JobData(BaseModel):
    id: int
    titulo: str
    data: str
    data_atualizacao: str = Field(alias="dataAtualizacao")
    salario: float = 0
    faixa_salarial: str = Field("", alias="faixaSalarial")
    faixa_salarial_id: int = Field(0, alias="faixaSalarialId")
    salario_a_combinar: bool = Field(False, alias="salarioACombinar")
    job_quantity: int = Field(1, alias="jobQuantity")
    emp_id: int = Field(alias="empId")
    company_size: str = Field("", alias="companySize")
    tipo_emp: str = Field("", alias="tipoEmp")
    local_preenchimento: int = Field(0, alias="localPreenchimento")
    possui_quest: bool = Field(False, alias="possuiQuest")
    descricao: str = ""
    perfil_id: int = Field(0, alias="perfilId")
    ppd_perfil_id: int = Field(0, alias="ppdPerfilId")
    hrenova: bool = False
    horario: str = ""
    info_adicional: str | None = Field("", alias="infoAdicional")
    regime_contrato: str = Field("", alias="regimeContrato")
    benef: list[str] = Field(default_factory=list)
    entrada_emp: str = Field("", alias="entradaEmp")
    emp_contratou: int = Field(0, alias="empContratou")
    grupo_midia: list = Field(default_factory=list, alias="grupoMidia")
    pja: bool = False
    origem_id: int = Field(0, alias="origemId")
    origem_agregador: bool = Field(False, alias="origemAgregador")
    agregador_url_cand: str = Field("", alias="agregadorUrlCand")
    habilidades: list[Habilidade] = Field(default_factory=list)
    ppd_info: PpdInfo = Field(default_factory=PpdInfo, alias="ppdInfo")
    ppd_filtro: list = Field(default_factory=list, alias="ppdFiltro")
    anunciante: Anunciante = Field(default_factory=lambda: Anunciante(nome="", confidencial=False))
    contratante: Anunciante = Field(default_factory=lambda: Anunciante(nome="", confidencial=False))
    vagas: list[VagaLocal] = Field(default_factory=list)
    score_match: bool = Field(False, alias="scoreMatch")
    is_panda_pe: bool = Field(False, alias="isPandaPe")

    model_config = {"populate_by_name": True}


class JobEntry(BaseModel):
    job_id: int
    score: float = 0
    can_apply_status: int = Field(alias="canApplyStatus")
    engaged_hirer: bool = Field(False, alias="engaged_hirer")
    job_boost: float = Field(1, alias="job_boost")
    job_boost_engagement: float = Field(1, alias="job_boost_engagement")
    matches_city_filter: bool = Field(False, alias="matches_city_filter")
    job_customized_data: JobData = Field(alias="job_customized_data")

    model_config = {"populate_by_name": True}

    @property
    def data(self) -> JobData:
        return self.job_customized_data

    @property
    def link(self) -> str:
        slug = _slugify(self.data.titulo)
        return f"https://www.catho.com.br/vagas/{slug}/{self.job_id}/"


class JobSearchData(BaseModel):
    jobs: list[JobEntry] = Field(default_factory=list)


class JobSearchResult(BaseModel):
    meta: dict = Field(default_factory=dict)
    data: JobSearchData = Field(default_factory=JobSearchData)


class JobSearch(BaseModel):
    query_params: dict = Field(default_factory=dict, alias="queryParams")
    job_search_result: JobSearchResult = Field(alias="jobSearchResult")

    model_config = {"populate_by_name": True}


class PageProps(BaseModel):
    job_search: JobSearch = Field(alias="jobSearch")

    model_config = {"populate_by_name": True}


class JobSearchResponse(BaseModel):
    page_props: PageProps = Field(alias="pageProps")

    model_config = {"populate_by_name": True}

    def get_jobs(self) -> list[JobEntry]:
        return self.page_props.job_search.job_search_result.data.jobs


def strict_json_schema(model: type[BaseModel]) -> dict:
    """Generate a JSON schema compatible with OpenAI strict mode.

    Adds 'additionalProperties': false to all object types recursively
    and ensures all properties are listed in 'required'.
    """
    schema = model.model_json_schema()
    _make_strict(schema)
    # Remove top-level $defs after inlining is not needed;
    # OpenAI accepts $defs as long as each object has additionalProperties: false
    if "$defs" in schema:
        for defn in schema["$defs"].values():
            _make_strict(defn)
    return schema


def _make_strict(schema: dict) -> None:
    """Recursively add additionalProperties: false and required to object schemas."""
    if schema.get("type") == "object" or "properties" in schema:
        schema["additionalProperties"] = False
        if "properties" in schema:
            # Always set required to ALL property keys (OpenAI strict mode requirement)
            schema["required"] = list(schema["properties"].keys())
    for value in schema.values():
        if isinstance(value, dict):
            _make_strict(value)
        elif isinstance(value, list):
            for item in value:
                if isinstance(item, dict):
                    _make_strict(item)


class JobAnalysis(BaseModel):
    score: int = Field(ge=0, le=100)
    boa_vaga: bool
    motivo: str
    salario_extraido: str | None = None


class BairroExtraction(BaseModel):
    bairro: str | None = None


class AnswerItem(BaseModel):
    pergunta: str
    tipo: str
    resposta: str | None = None
    option_id: int | None = None


class AnswerResponse(BaseModel):
    respostas: list[AnswerItem]
