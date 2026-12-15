from sqlalchemy import create_engine
from sqlalchemy.ext.automap import automap_base
from sqlalchemy.orm import sessionmaker
from environment.config import settings

DATABASE_URL = 'postgresql://%s:%s@%s:%s/%s?sslmode=%s' % (
    settings.PG_USER,
    settings.PG_PASSWORD,
    settings.PG_HOST,
    settings.PG_PORT,
    settings.PG_DATABASE,
    settings.PG_SSLMODE,
)

engine = create_engine(DATABASE_URL, echo=False)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

Base = automap_base()
Base.prepare(engine)

KnowledgeStore = Base.classes.knowledge_stores
KnowledgeDocument = Base.classes.knowledge_documents
Config = Base.classes.configs
Prompt = Base.classes.prompts