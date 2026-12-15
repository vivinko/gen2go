from sqlalchemy import create_engine
from sqlalchemy.ext.automap import automap_base
from sqlalchemy.orm import sessionmaker, relationship
from config import settings

DATABASE_URL = 'postgresql://%s:%s@%s:%s/%s?sslmode=%s' % (
    settings.PG_USER,
    settings.PG_PASSWORD,
    settings.PG_HOST,
    settings.PG_PORT,
    settings.PG_DATABASE,
    settings.PG_SSLMODE,
)

engine = create_engine(
    DATABASE_URL,
    echo=False,
    pool_size=5,
    max_overflow=10,
    pool_recycle=1800,
    pool_pre_ping=True
)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine, expire_on_commit=False)

Base = automap_base()
Base.prepare(engine)

Prompt = Base.classes.prompts
AIModel = Base.classes.ai_models
Prompt.ai_models = relationship(AIModel, foreign_keys=[Prompt.use_model_id], viewonly=True, lazy='joined')
Prompt.image_models = relationship(AIModel, foreign_keys=[Prompt.use_image_model_id], viewonly=True, lazy='joined')
PromptExample = Base.classes.prompt_examples
OutputParam = Base.classes.output_params
Group = Base.classes.auth_group
GroupProfile = Base.classes.group_profiles
Config = Base.classes.configs
KnowledgeStore = Base.classes.knowledge_stores
KnowledgeDocument = Base.classes.knowledge_documents
SearchEngine = Base.classes.search_engines
Tool = Base.classes.tools
ToolParam = Base.classes.tool_params

def get_db():
    db = SessionLocal()
    try:
        yield db
        db.commit()
    except:
        db.rollback()
        raise
    finally:
        db.close()
