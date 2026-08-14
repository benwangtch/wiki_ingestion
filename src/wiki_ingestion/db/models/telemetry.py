from sqlalchemy import TEXT, Column, Index, Integer
from sqlalchemy.dialects.postgresql import VARCHAR

from ..base import ID, CommonColumnModel, new_id


class WikiQueryLog(CommonColumnModel):
    """Retrieval telemetry.

    Two things you cannot tune without it: which pages are never retrieved (dead
    weight in the index) and which queries return nothing (gaps in the wiki, or
    descriptions that do not match how people actually ask).

    The list-valued columns are delimited TEXT to stay consistent with the rest
    of the schema, which avoids TEXT[] entirely.
    """

    __tablename__ = "wiki_query_log"

    query_log_id = Column(ID, primary_key=True, default=new_id)
    principal_id = Column(VARCHAR(256), nullable=True)
    query_text = Column(TEXT, nullable=False)
    expanded_terms = Column(TEXT, nullable=True)   # comma-delimited
    namespaces = Column(TEXT, nullable=True)       # comma-delimited
    hit_page_ids = Column(TEXT, nullable=True)     # comma-delimited
    latency_ms = Column(Integer, nullable=True)
    backend = Column(VARCHAR(32), nullable=True)   # local | paradedb

    __table_args__ = (Index(f"{__tablename__}_principal_id", "principal_id"),)
