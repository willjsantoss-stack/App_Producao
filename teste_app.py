import streamlit as st
import pandas as pd
from datetime import datetime, date, timedelta, time
import time as time_sys
import os
import io
import calendar
from PIL import Image
import plotly.express as px
import plotly.graph_objects as go
import psycopg
from sqlalchemy import create_engine
import requests
from io import BytesIO
from supabase import create_client, Client
import matplotlib
matplotlib.use('Agg') # Força o modo de servidor (Thread-Safe)
import matplotlib.pyplot as plt
import numpy as np

# ==========================================
# 1. CONFIGURAÇÕES E DIRETÓRIOS
# ==========================================
st.set_page_config(page_title="LEBR - Production Management", page_icon="⚡", layout="wide")

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
LOGO_DIR = os.path.join(BASE_DIR, 'Logo_Lucy')
PASTA_FOTOS = os.path.join(BASE_DIR, "Fotos_Retrabalho")

for p in [LOGO_DIR, PASTA_FOTOS]:
    os.makedirs(p, exist_ok=True)

# ==========================================
# 2. BANCO DE DADOS E SUPABASE (CONEXÃO SEGURA E FRESH)
# ==========================================
RAW_DB_URL = st.secrets["DATABASE_URL"]

DB_URL_DIRECT = RAW_DB_URL.replace("postgresql+psycopg2://", "postgresql://")
DB_URL_DIRECT = DB_URL_DIRECT.replace("postgresql+psycopg://", "postgresql://")
DB_URL_DIRECT = DB_URL_DIRECT.replace("postgres://", "postgresql://")

DB_URL_ALCHEMY = DB_URL_DIRECT.replace("postgresql://", "postgresql+psycopg://")

@st.cache_resource
def get_alchemy_engine():
    return create_engine(DB_URL_ALCHEMY, pool_pre_ping=True, pool_size=5, max_overflow=10, pool_recycle=1800)

@st.cache_resource
def get_supabase_client() -> Client:
    url_supa = st.secrets["SUPABASE_URL"]
    if url_supa.endswith("/rest/v1/"): 
        url_supa = url_supa.replace("/rest/v1/", "")
    key_supa = st.secrets["SUPABASE_KEY"]
    return create_client(url_supa, key_supa)

engine = get_alchemy_engine()
supabase_client = get_supabase_client()

# ==========================================
# CONEXÃO ISOLADA POR SESSÃO DE USUÁRIO
# ==========================================
if 'db_conn' not in st.session_state or st.session_state.db_conn.closed:
    st.session_state.db_conn = psycopg.connect(DB_URL_DIRECT)
    st.session_state.db_conn.autocommit = False

conn = st.session_state.db_conn
if conn.info.transaction_status != 0:
    conn.rollback()

cursor = conn.cursor()

# Função que empacota a criação das tabelas
def init_db():
    # Usa uma conexão dedicada com autocommit ativado apenas para a estrutura inicial
    with psycopg.connect(DB_URL_DIRECT, autocommit=True) as init_conn:
        with init_conn.cursor() as init_cur:
            init_cur.execute('CREATE TABLE IF NOT EXISTS apontamentos (id SERIAL PRIMARY KEY, data_registro TEXT, matricula TEXT, operador TEXT, so TEXT, customer TEXT, wo TEXT, product_name TEXT, unidade TEXT, atividade TEXT, tipo TEXT, tipo_erro TEXT, causador_erro TEXT, hora_inicio TEXT, hora_fim TEXT, horas_normais NUMERIC, he_50 NUMERIC, he_100 NUMERIC, descricao TEXT, foto_path TEXT, foto_depois_path TEXT, saldo_bh NUMERIC DEFAULT 0.0)')
            init_cur.execute('CREATE TABLE IF NOT EXISTS colaboradores (matricula TEXT PRIMARY KEY, nome TEXT, linha TEXT, data_admissao TEXT, data_demissao TEXT)')
            init_cur.execute('CREATE TABLE IF NOT EXISTS projetos (so TEXT, wo TEXT, customer TEXT, item TEXT, product_name TEXT, qtde INTEGER, status_producao TEXT, horas_vendidas NUMERIC, linha TEXT)')
            init_cur.execute('CREATE TABLE IF NOT EXISTS tipos_erro (erro TEXT PRIMARY KEY)')
            init_cur.execute('CREATE TABLE IF NOT EXISTS causadores_erro (causador TEXT PRIMARY KEY)')
            init_cur.execute('CREATE TABLE IF NOT EXISTS categorias_parada (categoria TEXT PRIMARY KEY)')
            init_cur.execute('CREATE TABLE IF NOT EXISTS calendario_lucy (week TEXT PRIMARY KEY, start_date TEXT, end_date TEXT, std_month TEXT, lucy_month TEXT)')
            init_cur.execute('CREATE TABLE IF NOT EXISTS feriados (data TEXT PRIMARY KEY, descricao TEXT)')
            init_cur.execute('CREATE TABLE IF NOT EXISTS ferias_colaboradores (id SERIAL PRIMARY KEY, matricula TEXT, data_inicio TEXT, data_fim TEXT)')
            init_cur.execute('CREATE TABLE IF NOT EXISTS banco_horas_log (id SERIAL PRIMARY KEY, matricula TEXT, data TEXT, horas_delta NUMERIC, operacao TEXT, justificativa TEXT)')
            init_cur.execute('CREATE TABLE IF NOT EXISTS parametros_jornada (id SERIAL PRIMARY KEY, data_inicio TEXT, data_fim TEXT, carga_seg_qui NUMERIC, carga_sexta NUMERIC, hora_saida_seg_qui TEXT, hora_saida_sexta TEXT)')
            init_cur.execute('CREATE TABLE IF NOT EXISTS planejamento (id SERIAL PRIMARY KEY, data_planejada TEXT, matricula TEXT, so TEXT, wo TEXT, unidade TEXT DEFAULT \'Geral\', horas_planejadas NUMERIC)')
            
            init_cur.execute('CREATE TABLE IF NOT EXISTS destinacoes_sobra (destinacao TEXT PRIMARY KEY)')
            init_cur.execute('''
                CREATE TABLE IF NOT EXISTS materiais_sobra (
                    id SERIAL PRIMARY KEY,
                    so TEXT,
                    codigo TEXT,
                    descricao TEXT,
                    quantidade INTEGER,
                    valor NUMERIC,
                    destinacao TEXT,
                    data_registro TIMESTAMP
                )
            ''')
            init_cur.execute("SELECT COUNT(*) FROM destinacoes_sobra")
            if init_cur.fetchone()[0] == 0:
                for d in ["Devolução Almoxarifado", "Sucata / Descarte", "Ajuste de BOM (Engenharia)"]:
                    init_cur.execute("INSERT INTO destinacoes_sobra (destinacao) VALUES (%s)", (d,))
            
            init_cur.execute("SELECT column_name FROM information_schema.columns WHERE table_name = 'materiais_sobra'")
            col_sob = [c[0] for c in init_cur.fetchall()]
            if 'observacao' not in col_sob:
                try: init_cur.execute("ALTER TABLE materiais_sobra ADD COLUMN observacao TEXT")
                except: pass

            init_cur.execute('''
                CREATE TABLE IF NOT EXISTS parametros_custos (
                    parametro TEXT PRIMARY KEY,
                    valor NUMERIC
                )
            ''')
            init_cur.execute("INSERT INTO parametros_custos (parametro, valor) VALUES ('taxa_hh', 77.17), ('taxa_oh', 1.7569) ON CONFLICT (parametro) DO NOTHING;")

            init_cur.execute('''
                CREATE TABLE IF NOT EXISTS itens_kanban (
                    codigo TEXT PRIMARY KEY,
                    descricao TEXT
                )
            ''')

            init_cur.execute('''
                CREATE TABLE IF NOT EXISTS itens_ignorados_auditoria (
                    codigo TEXT PRIMARY KEY,
                    descricao TEXT,
                    motivo TEXT
                )
            ''')

            init_cur.execute('''
                CREATE TABLE IF NOT EXISTS auditoria_3vias_historico (
                    id SERIAL PRIMARY KEY,
                    data_auditoria TIMESTAMP,
                    item TEXT,
                    descricao TEXT,
                    qtd_bom_inicial NUMERIC,
                    qtd_bom_final NUMERIC,
                    qtd_real NUMERIC,
                    desvio_engenharia NUMERIC,
                    desvio_fabrica NUMERIC,
                    valor_impacto NUMERIC,
                    status TEXT
                )
            ''')

            init_cur.execute('''
                CREATE TABLE IF NOT EXISTS motivos_auditoria (
                    motivo TEXT PRIMARY KEY
                )
            ''')

            init_cur.execute('''
                CREATE TABLE IF NOT EXISTS categorias_produto (
                    categoria TEXT PRIMARY KEY
                )
            ''')

            init_cur.execute("SELECT COUNT(*) FROM categorias_produto")
            if init_cur.fetchone()[0] == 0:
                default_cats = ["SmartClad", "AegisPlus L", "AegisPlus V", "AegisPlus C", "Aegis36 1W", "Aegis36 2W", "Aegis36 3W", "Aegis36 TopEx", "SmartCom"]
                for c in default_cats:
                    init_cur.execute("INSERT INTO categorias_produto (categoria) VALUES (%s) ON CONFLICT (categoria) DO NOTHING", (c,))
                
            init_cur.execute("SELECT COUNT(*) FROM motivos_auditoria")
            if init_cur.fetchone()[0] == 0:
                default_motivos = ["Scrap / Refugo", "Ajuste de Projeto (BOM)", "Quebra na Montagem", "Substituição de Material", "Perda de Processo", "Erro de Separação / Estoque"]
                for m in default_motivos:
                    init_cur.execute("INSERT INTO motivos_auditoria (motivo) VALUES (%s) ON CONFLICT (motivo) DO NOTHING", (m,))

            init_cur.execute('''
                CREATE TABLE IF NOT EXISTS projetistas (
                    id SERIAL PRIMARY KEY,
                    nome TEXT,
                    especialidade TEXT
                )
            ''')
            
            init_cur.execute("SELECT COUNT(*) FROM projetistas")
            if init_cur.fetchone()[0] == 0:
                equipe = [
                    ('Juliana', 'Elétrica'), ('Peterson', 'Elétrica'), ('Giliard', 'Elétrica'), ('Marilia', 'Elétrica'),
                    ('Rafael', 'Mecânica'), ('Arnaldo', 'Mecânica'), ('Daniel', 'Mecânica'), ('Almoxarifado', 'Logistica')
                ]
                for p in equipe:
                    init_cur.execute("INSERT INTO projetistas (nome, especialidade) VALUES (%s, %s)", p)

            init_cur.execute('''
                CREATE TABLE IF NOT EXISTS kanban_fases (
                    id SERIAL PRIMARY KEY,
                    so TEXT,
                    wo TEXT,
                    categoria TEXT, 
                    fase TEXT, 
                    responsavel TEXT, 
                    data_inicio TIMESTAMP,
                    data_prevista DATE,
                    data_fim TIMESTAMP,
                    status TEXT 
                )
            ''')

            init_cur.execute("SELECT column_name FROM information_schema.columns WHERE table_name = 'kanban_fases'")
            col_k = [c[0] for c in init_cur.fetchall()]
            if 'data_prevista' not in col_k:
                try: init_cur.execute("ALTER TABLE kanban_fases ADD COLUMN data_prevista DATE")
                except: pass
            if 'so' not in col_k:
                try: init_cur.execute("ALTER TABLE kanban_fases ADD COLUMN so TEXT")
                except: pass

            init_cur.execute('''
                CREATE TABLE IF NOT EXISTS kanban_materiais (
                    id SERIAL PRIMARY KEY,
                    wo TEXT,
                    codigo TEXT,
                    descricao TEXT,
                    quantidade INTEGER,
                    data_apontamento TIMESTAMP,
                    data_prevista_chegada DATE,
                    data_recebimento DATE,
                    status TEXT
                )
            ''')

            init_cur.execute("SELECT COUNT(*) FROM parametros_jornada")
            if init_cur.fetchone()[0] == 0:
                init_cur.execute("INSERT INTO parametros_jornada (data_inicio, data_fim, carga_seg_qui, carga_sexta, hora_saida_seg_qui, hora_saida_sexta) VALUES (%s, %s, %s, %s, %s, %s)", 
                               ('2020-01-01', None, 8.17, 6.25, '17:05', '15:00'))

            colunas_apontamentos = [
                ("customer", "TEXT"), ("tipo_erro", "TEXT"), ("causador_erro", "TEXT"),
                ("so", "TEXT"), ("product_name", "TEXT"), ("foto_path", "TEXT"),
                ("foto_depois_path", "TEXT"), ("saldo_bh", "NUMERIC DEFAULT 0.0"), ("linha", "TEXT")
            ]
            for col_nome, col_tipo in colunas_apontamentos:
                init_cur.execute(f"ALTER TABLE apontamentos ADD COLUMN IF NOT EXISTS {col_nome} {col_tipo}")

            init_cur.execute("ALTER TABLE projetos ADD COLUMN IF NOT EXISTS horas_vendidas NUMERIC DEFAULT 0.0")
            init_cur.execute("ALTER TABLE projetos ADD COLUMN IF NOT EXISTS linha TEXT")
            init_cur.execute("ALTER TABLE projetos ADD COLUMN IF NOT EXISTS categoria_produto TEXT")
            init_cur.execute("ALTER TABLE projetos ADD COLUMN IF NOT EXISTS data_inicio_prevista TEXT")
            init_cur.execute("ALTER TABLE projetos ADD COLUMN IF NOT EXISTS ordem_execucao INTEGER DEFAULT 1")
            init_cur.execute("ALTER TABLE projetos ADD COLUMN IF NOT EXISTS prioridade INTEGER DEFAULT 2")
            init_cur.execute("ALTER TABLE projetos ADD COLUMN IF NOT EXISTS max_ops INTEGER DEFAULT 1")
            init_cur.execute("ALTER TABLE planejamento ADD COLUMN IF NOT EXISTS unidade TEXT DEFAULT 'Geral'")

# Executa a criação das tabelas APENAS UMA VEZ no servidor (Global)
@st.cache_resource
def inicializar_banco_seguro(versao_schema: str):
    init_db()
    return True

# Sempre que adicionar novas colunas/tabelas em init_db(), incremente esta versão
inicializar_banco_seguro("v2_aps_2026")

st.markdown("""
    <style>
    .main { background-color: #f5f7f9; }
    .stButton>button { width: 100%; border-radius: 5px; background-color: #004a99; color: white; font-weight: bold; }
    .stTabs [aria-selected="true"] { background-color: #004a99 !important; color: white !important; }
    [data-testid="stMetricValue"] { font-size: 1.5rem !important; }
    </style>
    """, unsafe_allow_html=True)


def classificar_vinculo(matricula):
    """Matrícula só numérica = Contratado | Com letras (ex: Ter-01) = Terceiro."""
    return "Contratado" if str(matricula).strip().isdigit() else "Terceiro"

# ==========================================
# 3. MOTOR DE CÁLCULO E FUNÇÕES GLOBAIS
# ==========================================
def obter_parametros_dia(conn_db, data_ref):
    c = conn_db.cursor()
    data_str = data_ref.strftime('%Y-%m-%d')
    c.execute("""
        SELECT carga_seg_qui, carga_sexta, hora_saida_seg_qui, hora_saida_sexta 
        FROM parametros_jornada 
        WHERE data_inicio <= %s AND (data_fim IS NULL OR data_fim >= %s)
        ORDER BY data_inicio DESC LIMIT 1
    """, (data_str, data_str))
    res = c.fetchone()
    if res: return float(res[0]), float(res[1]), res[2], res[3]
    return 8.17, 6.25, "17:05", "15:00"

def calcular_horas_uteis_puras(inicio, fim, data_ref):
    t1, t2 = datetime.combine(data_ref, inicio), datetime.combine(data_ref, fim)
    if t2 < t1: t2 += timedelta(days=1)
    
    pausas = [(time(7,30), time(7,35)), (time(9,0), time(9,10)), (time(11,30), time(12,30))]
    if data_ref.weekday() <= 3:
        pausas.append((time(15,0), time(15,10)))
    
    total_h = (t2 - t1).total_seconds() / 3600.0
    for pi, pf in pausas:
        i1, i2 = max(t1, datetime.combine(data_ref, pi)), min(t2, datetime.combine(data_ref, pf))
        if i2 > i1: total_h -= (i2 - i1).total_seconds() / 3600.0
        
    return max(0, total_h)

def registrar_evento_banco(matricula, data, horas, tipo, obs):
    cursor.execute("INSERT INTO banco_horas_log (matricula, data, horas_delta, operacao, justificativa) VALUES (%s,%s,%s,%s,%s)",
                   (matricula, data, float(horas), tipo, obs))
    conn.commit()

def verificar_sabado_consecutivo(matricula, data_registro):
    data_atual = datetime.strptime(data_registro, "%d/%m/%Y").date()
    sabado_passado = (data_atual - timedelta(days=7)).strftime("%d/%m/%Y")
    c = conn.cursor()
    c.execute("SELECT COUNT(*) FROM apontamentos WHERE matricula=%s AND data_registro=%s AND tipo IN ('Produção Normal', 'Retrabalho')", (matricula, sabado_passado))
    return c.fetchone()[0] > 0

def recalcular_dia(conn_db, matricula, data_br):
    c = conn_db.cursor()
    c.execute("SELECT id, hora_inicio, hora_fim, tipo, atividade FROM apontamentos WHERE matricula=%s AND data_registro=%s ORDER BY hora_inicio", (matricula, data_br))
    registros = c.fetchall()
    if not registros: return
    
    data_ref = datetime.strptime(data_br, "%d/%m/%Y").date()
    c.execute("SELECT 1 FROM feriados WHERE data = %s", (data_ref.strftime("%Y-%m-%d"),))
    is_feriado = c.fetchone()
    is_domingo = data_ref.weekday() == 6
    is_sabado = data_ref.weekday() == 5
    is_100 = is_feriado or is_domingo
    
    # Lógica de Sábado Alternado (Se trabalhou no último, este é o 2º consecutivo)
    is_sabado_consecutivo = False
    if is_sabado:
        sabado_anterior = (data_ref - timedelta(days=7)).strftime("%d/%m/%Y")
        c.execute("SELECT COUNT(*) FROM apontamentos WHERE matricula=%s AND data_registro=%s AND tipo IN ('Produção Normal', 'Retrabalho')", (matricula, sabado_anterior))
        trabalhou_antes = c.fetchone()
        if trabalhou_antes and trabalhou_antes[0] > 0:
            is_sabado_consecutivo = True
    
    carga_sq, carga_sex, hs_sq, hs_sex = obter_parametros_dia(conn_db, data_ref)
    
    # ⚡ NOVAS REGRAS DE LIMITES DE BANCO DE HORAS
    if data_ref.weekday() <= 3: 
        carga_diaria = carga_sq
        limite_bh_extra = 85 / 60.0 # 1h25m convertidos para decimal
    elif data_ref.weekday() == 4: 
        carga_diaria = carga_sex
        limite_bh_extra = 3.5 # 3h30m convertidos para decimal
    else: 
        carga_diaria = 0.0 
        limite_bh_extra = 0.0
        
    carga_restante = carga_diaria
    
    for reg in registros:
        db_id, hi_str, hf_str, tipo, atividade = reg
        try: hi = datetime.strptime(hi_str, "%H:%M:%S").time()
        except: hi = datetime.strptime(hi_str, "%H:%M").time()
        try: hf = datetime.strptime(hf_str, "%H:%M:%S").time()
        except: hf = datetime.strptime(hf_str, "%H:%M").time()
        
        net_h = calcular_horas_uteis_puras(hi, hf, data_ref)
        n, e50, e100, s_bh = 0.0, 0.0, 0.0, 0.0
        
        if is_100:
            if tipo not in ["Falta/Atraso", "Atestado / Justificada"]:
                e100 = round(net_h, 2)
            else:
                n = round(net_h, 2)
        elif is_sabado:
            if tipo not in ["Falta/Atraso", "Atestado / Justificada"]:
                if is_sabado_consecutivo:
                    e100 = round(net_h, 2) # Sábado Consecutivo = Hora Extra (100% ou 50% dependendo do seu acordo, aqui joga pro HE integral)
                else:
                    s_bh = round(net_h, 2) # Primeiro Sábado = Banco de Horas Total
            else:
                n = round(net_h, 2)
        else: 
            # Dias de Semana (Segunda a Sexta)
            if tipo in ["Falta/Atraso", "Atestado / Justificada"]:
                if atividade and "Banco de Horas" in atividade:
                    n_calc = min(net_h, carga_restante)
                    carga_restante -= n_calc
                    s_bh = -round(net_h, 2) 
                    n = round(net_h, 2) 
                else:
                    n_calc = min(net_h, carga_restante)
                    carga_restante -= n_calc
                    n = round(net_h, 2)
            else:
                # SEPARAÇÃO AUTOMÁTICA (Regra de Negócio)
                n_calc = min(net_h, carga_restante)
                extra_calc = net_h - n_calc
                carga_restante -= n_calc
                
                n = round(n_calc, 2)
                if extra_calc > 0:
                    # Envia para BH até bater o limite, o que sobrar vira HE50
                    bh_aplicado = min(extra_calc, limite_bh_extra)
                    he50_aplicado = extra_calc - bh_aplicado
                    s_bh = round(bh_aplicado, 2)
                    e50 = round(he50_aplicado, 2)
            
        c.execute("UPDATE apontamentos SET horas_normais=%s, he_50=%s, he_100=%s, saldo_bh=%s WHERE id=%s", (n, e50, e100, s_bh, db_id))
    conn_db.commit()

def resolver_sobreposicoes(conn_db, matricula, data_br, hi_novo, hf_novo, data_ref):
    c = conn_db.cursor()
    c.execute("SELECT * FROM apontamentos WHERE matricula = %s AND data_registro = %s", (matricula, data_br))
    registros = c.fetchall()
    if not registros: return
        
    colunas = [desc[0] for desc in c.description]
    idx_id = colunas.index('id')
    idx_hi = colunas.index('hora_inicio')
    idx_hf = colunas.index('hora_fim')
    
    for reg in registros:
        db_id = reg[idx_id]
        db_hi_str = reg[idx_hi]
        db_hf_str = reg[idx_hf]
        
        try: db_hi = datetime.strptime(db_hi_str, "%H:%M:%S").time()
        except: db_hi = datetime.strptime(db_hi_str, "%H:%M").time()
        try: db_hf = datetime.strptime(db_hf_str, "%H:%M:%S").time()
        except: db_hf = datetime.strptime(db_hf_str, "%H:%M").time()
        
        if db_hi < hf_novo and db_hf > hi_novo:
            if db_hi < hi_novo and db_hf > hf_novo:
                c.execute("UPDATE apontamentos SET hora_fim=%s WHERE id=%s", (str(hi_novo), db_id))
                dados_insert = list(reg)
                dados_insert[idx_hi] = str(hf_novo) 
                dados_insert[idx_hf] = str(db_hf)
                cols_insert = ", ".join(colunas[1:]) 
                vals_insert = tuple(dados_insert[1:])
                placeholders = ", ".join(["%s"] * len(vals_insert))
                c.execute(f"INSERT INTO apontamentos ({cols_insert}) VALUES ({placeholders})", vals_insert)
            elif db_hi < hi_novo and db_hf <= hf_novo:
                c.execute("UPDATE apontamentos SET hora_fim=%s WHERE id=%s", (str(hi_novo), db_id))
            elif db_hi >= hi_novo and db_hf > hf_novo:
                c.execute("UPDATE apontamentos SET hora_inicio=%s WHERE id=%s", (str(hf_novo), db_id))
            elif db_hi >= hi_novo and db_hf <= hf_novo:
                c.execute("DELETE FROM apontamentos WHERE id=%s", (db_id,))
    conn_db.commit()

def padronizar_datas_para_tela(df, colunas):
    for col in colunas:
        if col in df.columns:
            df[col] = pd.to_datetime(df[col], errors='coerce').dt.strftime('%d/%m/%Y')
            df[col] = df[col].fillna("")
    return df

def formatar_datas_para_banco(df, colunas):
    for col in colunas:
        if col in df.columns:
            # O dayfirst=True obriga o sistema a respeitar o formato Dia/Mês/Ano
            df[col] = pd.to_datetime(df[col], dayfirst=True, errors='coerce').dt.strftime('%Y-%m-%d')
            df[col] = df[col].fillna("")
    return df

# FUNÇÕES DO RELATÓRIO RH E PDF
def color_ponto(val):
    if val == "-": return 'background-color: #f8f9fa; color: #ced4da;'
    if isinstance(val, (int, float)):
        if val < -0.05: return 'background-color: #f8d7da; color: #721c24;' 
        elif val > 0.05: return 'background-color: #fff3cd; color: #856404;' 
        else: return 'background-color: #d4edda; color: #155724;' 
    return ''

def limpa_texto_pdf(texto):
    if not texto or pd.isna(texto): return ""
    texto = str(texto)
    texto = texto.replace('⚠️', '[Atenção]').replace('✔️', '[OK]').replace('📋', '[Doc]')
    return texto.encode('latin-1', 'replace').decode('latin-1')

def preparar_imagem_pdf(caminho):
    if not caminho or caminho == 'N/A': return None 
    
    try:
        if str(caminho).startswith("http"):
            # Nova lógica: Baixa a foto direto do Supabase Storage
            response = requests.get(caminho)
            if response.status_code != 200: return None
            img = Image.open(BytesIO(response.content))
        else:
            # Lógica antiga (Retrocompatibilidade): Lê o arquivo antigo salvo localmente
            nome_arquivo = os.path.basename(str(caminho).replace('\\', '/'))
            caminho_real = os.path.join(PASTA_FOTOS, nome_arquivo)
            if not os.path.exists(caminho_real) or os.path.getsize(caminho_real) == 0: 
                return None 
            img = Image.open(caminho_real)

        if img.mode != 'RGB': img = img.convert('RGB')
        target_ratio = 4 / 3
        img_ratio = img.width / img.height
        if img_ratio > target_ratio: 
            new_w = int(img.height * target_ratio)
            offset = (img.width - new_w) / 2
            img = img.crop((offset, 0, offset + new_w, img.height))
        elif img_ratio < target_ratio: 
            new_h = int(img.width / target_ratio)
            offset = (img.height - new_h) / 2
            img = img.crop((0, offset, img.width, offset + new_h))
            
        img = img.resize((800, 600))
        
        # Salva a imagem processada temporariamente para o FPDF conseguir ler
        caminho_pdf = os.path.join(PASTA_FOTOS, f"temp_pdf_{int(time_sys.time() * 1000)}.jpg")
        img.save(caminho_pdf, "JPEG", quality=85)
        return caminho_pdf
    except Exception as e: 
        print(f"Erro ao processar imagem: {e}")
        return None
# ==========================================
# MOTOR APS LITE - ALOCAÇÃO AUTOMÁTICA (FASE 2)
# ==========================================
def _normalizar_etapa(texto: str) -> str:
    t = str(texto or "").strip().lower()
    if "mec" in t:
        return "Mecânica"
    if "elét" in t or "elet" in t:
        return "Elétrica"
    if "disj" in t:
        return "Disjuntor"
    if "test" in t:
        return "Teste"
    return str(texto or "").strip()


def render_config_etapas_so(so_id: str, df_colabs_ativos: pd.DataFrame) -> dict:
    """Configura ordem, data, regra (paralelo/%), tamanho de grupo e operadores opcionais por etapa."""
    etapas_editaveis = ["Mecânica", "Elétrica", "Disjuntor"]
    config_so = {}

    df_c_norm = df_colabs_ativos.copy() if df_colabs_ativos is not None and not df_colabs_ativos.empty else pd.DataFrame(columns=['matricula', 'nome', 'linha'])
    if not df_c_norm.empty:
        df_c_norm['etapa_norm'] = df_c_norm['linha'].apply(_normalizar_etapa)

    for idx, etapa in enumerate(etapas_editaveis, start=1):
        st.markdown(f"**🔹 {etapa}**")
        c1, c2, c3, c4 = st.columns([1.0, 1.3, 1.6, 1.0])

        with c1:
            ordem = st.number_input(
                f"Ordem ({etapa})",
                min_value=1, max_value=3, value=idx, step=1,
                key=f"aps_{so_id}_{etapa}_ordem"
            )
        with c2:
            dt_ini = st.date_input(
                f"Início ({etapa})",
                value=date.today(), format="DD/MM/YYYY",
                key=f"aps_{so_id}_{etapa}_dt"
            )
        with c3:
            if ordem == 1:
                modo = "Início Direto"
                st.text_input("Regra", value=modo, disabled=True, key=f"aps_{so_id}_{etapa}_modo_fix")
            else:
                modo = st.selectbox(
                    "Regra",
                    options=["Paralelo", "Após % da anterior"],
                    key=f"aps_{so_id}_{etapa}_modo"
                )
        with c4:
            if ordem == 1 or modo == "Paralelo":
                perc = 0
                st.number_input("% Gatilho", min_value=0, max_value=100, value=0, disabled=True, key=f"aps_{so_id}_{etapa}_perc_fix")
            else:
                perc = st.number_input("% Gatilho", min_value=1, max_value=100, value=100, step=10, key=f"aps_{so_id}_{etapa}_perc")

        # Operadores disponíveis para esta etapa
        ops_etapa = df_c_norm[df_c_norm['etapa_norm'] == etapa] if not df_c_norm.empty else pd.DataFrame()
        opcoes_ops = [f"{r['matricula']} - {r['nome']}" for _, r in ops_etapa.iterrows()]

        ops_escolhidos_mats = []
        qtd_grupo = 1
        iniciar_junto = False

        if etapa == "Elétrica":
            # Regra de negócio: Elétrica é sempre individual (1 operador)
            op_sel_el = st.selectbox(
                "Operador Elétrica (Sempre Individual — deixe Automático ou escolha 1):",
                options=["🤖 Automático (Por Capacidade)"] + opcoes_ops,
                key=f"aps_{so_id}_{etapa}_op_ind"
            )
            if op_sel_el != "🤖 Automático (Por Capacidade)":
                ops_escolhidos_mats = [op_sel_el.split(" - ")[0].strip()]
            qtd_grupo = 1
        elif etapa == "Mecânica":
            # Regra de negócio: Mecânica geralmente em grupo
            cm1, cm2, cm3 = st.columns([1.0, 2.2, 1.3])
            qtd_grupo = cm1.number_input(
                "Qtd. no Grupo:",
                min_value=1, max_value=10, value=2, step=1,
                key=f"aps_{so_id}_{etapa}_qtd_grp",
                help="Usado quando nenhum operador específico é selecionado."
            )
            ops_sel_mec = cm2.multiselect(
                "Equipe Específica (Opcional — vazio = Automático):",
                options=opcoes_ops,
                key=f"aps_{so_id}_{etapa}_ops_grp"
            )
            iniciar_junto = cm3.checkbox(
                "Iniciar grupo junto",
                value=True,
                key=f"aps_{so_id}_{etapa}_junto",
                help="Aguarda o primeiro dia em que todos do grupo estejam livres juntos."
            )
            if ops_sel_mec:
                ops_escolhidos_mats = [o.split(" - ")[0].strip() for o in ops_sel_mec]
                qtd_grupo = len(ops_escolhidos_mats)
        else:
            ops_sel_out = st.multiselect(
                f"Operador(es) {etapa} (Opcional — vazio = Automático):",
                options=opcoes_ops,
                key=f"aps_{so_id}_{etapa}_ops_out"
            )
            if ops_sel_out:
                ops_escolhidos_mats = [o.split(" - ")[0].strip() for o in ops_sel_out]
                qtd_grupo = len(ops_escolhidos_mats)

        config_so[etapa] = {
            "ordem": int(ordem),
            "data_inicio": dt_ini,
            "modo": modo,
            "percentual": int(perc),
            "operadores_especificos": ops_escolhidos_mats,
            "qtd_grupo": int(qtd_grupo),
            "iniciar_junto": bool(iniciar_junto)
        }
        st.divider()

    st.info("⚡ **Teste (Automático — Última Etapa):** inicia automaticamente após finalizar 100% da **Mecânica** e da **Elétrica**.")
    return config_so


def executar_motor_alocacao_automatica(
    df_wos_alvo,
    df_colabs,
    df_plan_existente,
    feriados_set,
    ferias_set,
    ausencias_dict,
    df_params_jornada,
    fator_seguranca_pct=10,
    horizonte_dias=180,
    regras_etapas_so=None
):
    if df_wos_alvo.empty or df_colabs.empty:
        return pd.DataFrame(), ["Nenhuma WO pendente ou colaborador ativo encontrado."]

    regras_etapas_so = regras_etapas_so or {}

    # 1. Cache rápido de carga diária por data
    params_list = []
    for _, r in df_params_jornada.iterrows():
        params_list.append((
            str(r['data_inicio']),
            None if pd.isna(r['data_fim']) or str(r['data_fim']).strip() == '' else str(r['data_fim']),
            float(r['carga_seg_qui']),
            float(r['carga_sexta'])
        ))

    def get_cap_dia(d):
        if d.weekday() >= 5:
            return 0.0
        d_iso = d.strftime("%Y-%m-%d")
        if d_iso in feriados_set:
            return 0.0
        for d_ini, d_fim, c_sq, c_sx in params_list:
            if d_ini <= d_iso and (d_fim is None or d_fim >= d_iso):
                return c_sq if d.weekday() <= 3 else c_sx
        return 8.17 if d.weekday() <= 3 else 6.25

    # 2. Mapa de ocupação atual
    ocupacao = {}
    carga_total_op = {}
    if not df_plan_existente.empty:
        for _, r in df_plan_existente.iterrows():
            m = str(r['matricula']).strip()
            dt_iso = str(r['data_planejada']).strip()
            h = float(r['horas_planejadas'] or 0.0)
            ocupacao[(m, dt_iso)] = ocupacao.get((m, dt_iso), 0.0) + h
            carga_total_op[m] = carga_total_op.get(m, 0.0) + h

    for (m, dt_iso), h_aus in ausencias_dict.items():
        ocupacao[(m, dt_iso)] = ocupacao.get((m, dt_iso), 0.0) + float(h_aus or 0.0)

    # 3. Preparação dos colaboradores
    df_c = df_colabs.copy()
    df_c['matricula'] = df_c['matricula'].astype(str).str.strip()
    df_c['linha_norm'] = df_c['linha'].fillna("").astype(str).str.strip()
    df_c['d_adm'] = pd.to_datetime(df_c['data_admissao'], errors='coerce').dt.date.fillna(date.min)

    # 4. Aplica regras de data/ordem vindas da tela (e trava Teste sempre por último = 99)
    df_w = df_wos_alvo.copy()
    df_w['prioridade'] = pd.to_numeric(df_w['prioridade'], errors='coerce').fillna(2).astype(int)
    df_w['ordem_execucao'] = pd.to_numeric(df_w['ordem_execucao'], errors='coerce').fillna(1).astype(int)
    df_w['max_ops'] = pd.to_numeric(df_w['max_ops'], errors='coerce').fillna(1).astype(int).clip(lower=1)
    df_w['horas_vendidas'] = pd.to_numeric(df_w['horas_vendidas'], errors='coerce').fillna(0.0)
    df_w['dt_prev'] = pd.to_datetime(df_w['data_inicio_prevista'], errors='coerce').dt.date.fillna(date.today())
    df_w['etapa_norm'] = df_w['linha'].apply(_normalizar_etapa)

    for idx_w, r_w in df_w.iterrows():
        so_w = str(r_w['so']).strip()
        et_w = r_w['etapa_norm']
        if et_w == "Teste":
            df_w.at[idx_w, 'ordem_execucao'] = 99
        elif so_w in regras_etapas_so and et_w in regras_etapas_so[so_w]:
            cfg_e = regras_etapas_so[so_w][et_w]
            df_w.at[idx_w, 'ordem_execucao'] = cfg_e['ordem']
            df_w.at[idx_w, 'dt_prev'] = cfg_e['data_inicio']

    so_rank = df_w.groupby('so').agg(
        so_prio=('prioridade', 'min'),
        so_dt=('dt_prev', 'min')
    ).reset_index()
    df_w = pd.merge(df_w, so_rank, on='so', how='left')
    df_w = df_w.sort_values(by=['so_prio', 'so_dt', 'so', 'ordem_execucao', 'prioridade', 'wo']).reset_index(drop=True)

    hoje = date.today()
    alocacoes_novas = []
    alertas = []
    fim_etapa = {}
    fim_por_etapa_nome = {}
    diario_etapa = {}

    def data_atingiu_percentual(so_k, ordem_ant, perc):
        mapa_dias = diario_etapa.get((so_k, ordem_ant), {})
        if not mapa_dias:
            return None
        total_h = sum(mapa_dias.values())
        if total_h <= 0:
            return max(mapa_dias.keys())
        alvo_h = total_h * (perc / 100.0)
        acum = 0.0
        for d_k in sorted(mapa_dias.keys()):
            acum += mapa_dias[d_k]
            if acum + 0.01 >= alvo_h:
                return d_k + timedelta(days=1) if perc >= 100 else d_k
        return max(mapa_dias.keys()) + timedelta(days=1)

    def primeiro_dia_livre(mat, d_adm, dt_inicio):
        for offset in range(horizonte_dias):
            d = dt_inicio + timedelta(days=offset)
            if d < d_adm or (mat, d) in ferias_set:
                continue
            cap = get_cap_dia(d)
            if cap <= 0.05:
                continue
            usado = ocupacao.get((mat, d.strftime("%Y-%m-%d")), 0.0)
            if (cap - usado) > 0.25:
                return d
        return dt_inicio + timedelta(days=horizonte_dias)

    # 5. Loop principal de alocação
    for _, wo_row in df_w.iterrows():
        so_id = str(wo_row['so']).strip()
        wo_id = str(wo_row['wo']).strip()
        linha_wo = str(wo_row['linha'] or "").strip()
        etapa_norm = wo_row['etapa_norm']
        ordem = int(wo_row['ordem_execucao'])
        max_ops = int(wo_row['max_ops'])
        horas_base = float(wo_row['horas_vendidas'])
        unidade_wo = str(wo_row.get('unidade', 'Geral') or 'Geral').strip()

        if horas_base <= 0:
            alertas.append(f"⚠️ WO {wo_id} (SO {so_id}) ignorada: horas vendidas zeradas.")
            continue

        horas_totais = round(horas_base * (1.0 + fator_seguranca_pct / 100.0), 2)
        dt_min = max(wo_row['dt_prev'], hoje)

        cfg_e = regras_etapas_so.get(so_id, {}).get(etapa_norm, {})

        # Regra 1: Teste sempre aguarda término de 100% da Mecânica e Elétrica
        if etapa_norm == "Teste":
            fins_req = [
                fim_por_etapa_nome[(so_id, req)]
                for req in ["Mecânica", "Elétrica"]
                if (so_id, req) in fim_por_etapa_nome
            ]
            if fins_req:
                dt_min = max(hoje, max(fins_req) + timedelta(days=1))
        # Regra 2: Etapas configuradas com Paralelo ou % da anterior
        elif cfg_e:
            if cfg_e.get("modo") == "Após % da anterior" and ordem > 1:
                ordens_ant = [o for (s, o) in diario_etapa.keys() if s == so_id and o < ordem]
                if ordens_ant:
                    ordem_prev = max(ordens_ant)
                    dt_gatilho = data_atingiu_percentual(so_id, ordem_prev, cfg_e.get("percentual", 100))
                    if dt_gatilho:
                        dt_min = max(dt_min, dt_gatilho)
        # Regra padrão (usada pelo Simulador ou WOs sem regra customizada)
        elif ordem > 1:
            etapas_ant = [dt_f for (s, o), dt_f in fim_etapa.items() if s == so_id and o < ordem]
            if etapas_ant:
                dt_min = max(dt_min, max(etapas_ant) + timedelta(days=1))

        # Seleção de operadores: respeita escolha específica se houver
        ops_especificos = cfg_e.get("operadores_especificos", []) if cfg_e else []
        if ops_especificos:
            ops_linha = df_c[df_c['matricula'].isin(ops_especificos)]
        else:
            ops_linha = df_c[df_c['linha_norm'] == linha_wo]

        if ops_linha.empty:
            alertas.append(f"❌ WO {wo_id} (SO {so_id}): nenhum colaborador ativo encontrado para '{linha_wo}'.")
            continue

        candidatos = []
        for _, op in ops_linha.iterrows():
            m = op['matricula']
            d_livre = primeiro_dia_livre(m, op['d_adm'], dt_min)
            candidatos.append((d_livre, carga_total_op.get(m, 0.0), m, op['nome'], op['d_adm']))

        candidatos.sort(key=lambda x: (x[0], x[1]))

        # Regra de negócio: Elétrica é sempre individual (1 operador)
        if etapa_norm == "Elétrica":
            qtd_ops = 1
        elif ops_especificos:
            qtd_ops = len(candidatos)
        elif cfg_e and cfg_e.get("qtd_grupo"):
            qtd_ops = min(int(cfg_e["qtd_grupo"]), len(candidatos))
        else:
            qtd_ops = min(max_ops, len(candidatos))

        escolhidos = candidatos[:qtd_ops]

        # Sincronização de grupo na Mecânica (evita dessincronia de início)
        dt_inicio_efetiva = dt_min
        if len(escolhidos) > 1 and cfg_e.get("iniciar_junto", False):
            dt_inicio_efetiva = max(dt_min, max(c[0] for c in escolhidos))

        horas_por_op = round(horas_totais / qtd_ops, 2)
        maior_data_wo = dt_inicio_efetiva

        for _, _, mat_op, nome_op, d_adm_op in escolhidos:
            horas_rest = horas_por_op
            d_loop = dt_inicio_efetiva
            passos = 0

            while horas_rest > 0.01 and passos < horizonte_dias:
                passos += 1
                d_iso = d_loop.strftime("%Y-%m-%d")

                if d_loop < d_adm_op or (mat_op, d_loop) in ferias_set:
                    d_loop += timedelta(days=1)
                    continue

                cap = get_cap_dia(d_loop)
                if cap <= 0.05:
                    d_loop += timedelta(days=1)
                    continue

                usado = ocupacao.get((mat_op, d_iso), 0.0)
                livre = round(cap - usado, 2)

                if livre > 0.05:
                    alocar = round(min(livre, horas_rest), 2)
                    alocacoes_novas.append({
                        'data_planejada': d_iso,
                        'matricula': mat_op,
                        'operador': nome_op,
                        'linha': linha_wo,
                        'so': so_id,
                        'customer': wo_row.get('customer', ''),
                        'wo': wo_id,
                        'product_name': wo_row.get('product_name', ''),
                        'unidade': unidade_wo,
                        'ordem_execucao': ordem,
                        'prioridade': int(wo_row['prioridade']),
                        'horas_planejadas': alocar
                    })
                    ocupacao[(mat_op, d_iso)] = round(usado + alocar, 2)
                    carga_total_op[mat_op] = round(carga_total_op.get(mat_op, 0.0) + alocar, 2)
                    horas_rest = round(horas_rest - alocar, 2)

                    chave_et = (so_id, ordem)
                    if chave_et not in diario_etapa:
                        diario_etapa[chave_et] = {}
                    diario_etapa[chave_et][d_loop] = diario_etapa[chave_et].get(d_loop, 0.0) + alocar

                    if d_loop > maior_data_wo:
                        maior_data_wo = d_loop

                d_loop += timedelta(days=1)

            if horas_rest > 0.05:
                alertas.append(f"⚠️ WO {wo_id} ({nome_op}): faltou capacidade no horizonte de {horizonte_dias} dias ({horas_rest:.2f}h não alocadas).")

        chave_etapa = (so_id, ordem)
        if chave_etapa not in fim_etapa or maior_data_wo > fim_etapa[chave_etapa]:
            fim_etapa[chave_etapa] = maior_data_wo

        chave_nome = (so_id, etapa_norm)
        if chave_nome not in fim_por_etapa_nome or maior_data_wo > fim_por_etapa_nome[chave_nome]:
            fim_por_etapa_nome[chave_nome] = maior_data_wo

    return pd.DataFrame(alocacoes_novas), alertas

# ==========================================
# 4. SIDEBAR OPERACIONAL
# ==========================================
with st.sidebar:
    logo = next((f for f in os.listdir(LOGO_DIR) if f.lower().startswith('logo')), None)
    if logo: st.image(os.path.join(LOGO_DIR, logo), width='stretch')
    st.write("---")
    
    h_iso, h_br = date.today().strftime("%Y-%m-%d"), date.today().strftime("%d/%m/%Y")
    
    cursor.execute("SELECT COUNT(*) FROM colaboradores WHERE data_demissao IS NULL OR data_demissao = ''")
    total_o = cursor.fetchone()[0]
    
    cursor.execute("SELECT COUNT(DISTINCT matricula) FROM ferias_colaboradores WHERE %s BETWEEN data_inicio AND data_fim", (h_iso,))
    ferias_o = cursor.fetchone()[0]
    
    cursor.execute("SELECT COUNT(DISTINCT matricula) FROM apontamentos WHERE data_registro = %s AND tipo IN ('Atestado / Justificada', 'Falta/Atraso') AND atividade != 'Banco de Horas'", (h_br,))
    ausentes_o = cursor.fetchone()[0]
    
    st.metric("Capacidade Ativa Hoje", f"{max(0, total_o - ferias_o - ausentes_o)} Ops")
    st.caption("Visão focada em gestão de Ponto e Produção")

    st.write("---")
    with st.expander("⏱️ Conferência de Ponto (Excel)"):
        st.write("Exporte os apontamentos para cruzar com o relatório do RH.")
        tipo_ext = st.radio("Período:", ["Mês Atual", "Mês Anterior", "Semana Atual"])
        
        # Só vai ao banco de dados se o utilizador clicar para gerar
        if st.button("🔄 Processar Dados de Ponto", use_container_width=True):
            with st.spinner("Extraindo dados..."):
                df_ponto = pd.read_sql_query("""
                    SELECT a.data_registro as "Data", a.matricula as "Matricula", a.operador as "Operador", 
                           COALESCE(a.linha, c.linha) as "Linha Atuação", a.hora_inicio as "Inicio", a.hora_fim as "Fim", 
                           a.horas_normais as "Normais(h)", a.he_50 as "HE50(h)", a.he_100 as "HE100(h)", a.saldo_bh as "Banco(h)",
                           a.tipo as "Tipo", a.atividade as "Atividade", a.so as "SO", a.customer as "Cliente", a.wo as "WO", a.product_name as "Produto", 
                           a.unidade as "Unidade", a.descricao as "Observacoes"
                    FROM apontamentos a
                    LEFT JOIN colaboradores c ON a.matricula = c.matricula
                """, engine)
                
                df_ponto['data_dt'] = pd.to_datetime(df_ponto['Data'], format='%d/%m/%Y', errors='coerce')
                
                hoje_ponto = date.today()
                if tipo_ext == "Mês Atual":
                    df_fil = df_ponto[(df_ponto['data_dt'].dt.year == hoje_ponto.year) & (df_ponto['data_dt'].dt.month == hoje_ponto.month)]
                    arq_nome = f"Conferencia_Ponto_Mensal_{hoje_ponto.strftime('%m_%Y')}.xlsx"
                elif tipo_ext == "Mês Anterior":
                    primeiro_dia_mes_atual = hoje_ponto.replace(day=1)
                    mes_ant = primeiro_dia_mes_atual - timedelta(days=1)
                    df_fil = df_ponto[(df_ponto['data_dt'].dt.year == mes_ant.year) & (df_ponto['data_dt'].dt.month == mes_ant.month)]
                    arq_nome = f"Conferencia_Ponto_Mes_Anterior_{mes_ant.strftime('%m_%Y')}.xlsx"
                else:
                    start_week = hoje_ponto - timedelta(days=hoje_ponto.weekday())
                    end_week = start_week + timedelta(days=6)
                    df_fil = df_ponto[(df_ponto['data_dt'].dt.date >= start_week) & (df_ponto['data_dt'].dt.date <= end_week)]
                    arq_nome = f"Conferencia_Ponto_Semanal_{start_week.strftime('%d%m')}_a_{end_week.strftime('%d%m')}.xlsx"
                    
                if not df_fil.empty:
                    df_fil = df_fil.sort_values(by=['Operador', 'data_dt', 'Inicio']).drop(columns=['data_dt']) 
                    output = io.BytesIO()
                    with pd.ExcelWriter(output, engine='openpyxl') as writer:
                        df_fil.to_excel(writer, index=False, sheet_name='Ponto')
                    
                    st.session_state['excel_ponto_pronto'] = output.getvalue()
                    st.session_state['excel_ponto_nome'] = arq_nome
                else:
                    st.warning("Nenhum apontamento registrado neste período.")
                    
        if 'excel_ponto_pronto' in st.session_state:
            st.download_button(label="📥 Baixar Excel Processado", data=st.session_state['excel_ponto_pronto'], file_name=st.session_state['excel_ponto_nome'], mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", width="stretch")

    with st.expander("🏦 Extrato Banco de Horas (Excel)"):
        st.write("Consulte horas geradas (crédito), folgas (débito) e o saldo agregado no período.")
        
        df_colabs_bh = pd.read_sql_query(
            "SELECT matricula, nome FROM colaboradores ORDER BY nome", engine
        )
        opcoes_colab_bh = ["- Todos os Colaboradores -"] + [
            f"{r['matricula']} - {r['nome']}" for _, r in df_colabs_bh.iterrows()
        ]
        
        colab_bh_sel = st.selectbox("Colaborador:", opcoes_colab_bh, key="sb_colab_bh_rel")
        
        hoje_bh = date.today()
        dt_ini_bh = st.date_input(
            "Data Início:", value=hoje_bh.replace(day=1), format="DD/MM/YYYY", key="dt_ini_bh_rel"
        )
        dt_fim_bh = st.date_input(
            "Data Fim:", value=hoje_bh, format="DD/MM/YYYY", key="dt_fim_bh_rel"
        )
        incluir_outras_faltas = st.checkbox(
            "Incluir outras faltas/atrasos (sem impacto no BH)",
            value=False,
            key="chk_outras_faltas_bh"
        )
        
        if st.button("🔄 Gerar Relatório de BH", use_container_width=True, key="btn_gerar_bh_rel"):
            if dt_ini_bh > dt_fim_bh:
                st.error("❌ A Data Início não pode ser maior que a Data Fim.")
            else:
                with st.spinner("Calculando Banco de Horas..."):
                    if colab_bh_sel != "- Todos os Colaboradores -":
                        mat_bh = colab_bh_sel.split(" - ")[0].strip()
                        df_bh_raw = pd.read_sql_query("""
                            SELECT data_registro, matricula, operador, hora_inicio, hora_fim,
                                   tipo, atividade, horas_normais, saldo_bh, descricao
                            FROM apontamentos
                            WHERE matricula = %(mat)s
                        """, engine, params={"mat": mat_bh})
                        nome_arq_colab = mat_bh
                    else:
                        df_bh_raw = pd.read_sql_query("""
                            SELECT data_registro, matricula, operador, hora_inicio, hora_fim,
                                   tipo, atividade, horas_normais, saldo_bh, descricao
                            FROM apontamentos
                        """, engine)
                        nome_arq_colab = "Todos"
                    
                    if not df_bh_raw.empty:
                        df_bh_raw['data_dt'] = pd.to_datetime(
                            df_bh_raw['data_registro'], format='%d/%m/%Y', errors='coerce'
                        )
                        df_bh_fil = df_bh_raw[
                            (df_bh_raw['data_dt'].dt.date >= dt_ini_bh) &
                            (df_bh_raw['data_dt'].dt.date <= dt_fim_bh)
                        ].copy()
                    else:
                        df_bh_fil = pd.DataFrame()
                    
                    if not df_bh_fil.empty:
                        def calc_movimento_bh(r):
                            val_bh = float(r['saldo_bh'] or 0.0)
                            h_norm = float(r['horas_normais'] or 0.0)
                            # Crédito (positivo): horas extras acumuladas ou sábado trabalhado
                            if val_bh > 0 and 'Banco de Horas' not in str(r['atividade']):
                                return round(val_bh, 2)
                            # Débito (negativo): colaborador dispensado / em casa por Banco de Horas
                            if val_bh < 0:
                                return round(val_bh, 2)
                            if 'Banco de Horas' in str(r['atividade']) and h_norm > 0:
                                return -round(h_norm, 2)
                            return 0.0

                        df_bh_fil['Horas Banco no Dia (h)'] = df_bh_fil.apply(calc_movimento_bh, axis=1)
                        
                        # Filtra movimentações de BH (e opcionalmente outras faltas/atrasos)
                        if incluir_outras_faltas:
                            mask_mov = (
                                (df_bh_fil['Horas Banco no Dia (h)'] != 0) |
                                (df_bh_fil['tipo'].isin(['Falta/Atraso', 'Atestado / Justificada']))
                            )
                        else:
                            mask_mov = df_bh_fil['Horas Banco no Dia (h)'] != 0

                        df_bh_mov = df_bh_fil[mask_mov].copy()
                        
                        if not df_bh_mov.empty:
                            # Ordenação cronológica obrigatória antes de calcular o acumulado
                            df_bh_mov = df_bh_mov.sort_values(
                                by=['operador', 'matricula', 'data_dt', 'hora_inicio']
                            ).reset_index(drop=True)
                            
                            # Cálculo do Saldo Agregado (acumulado dia a dia por colaborador)
                            df_bh_mov['Saldo Agregado (h)'] = (
                                df_bh_mov.groupby('matricula')['Horas Banco no Dia (h)']
                                .cumsum()
                                .round(2)
                            )
                            
                            # Colunas auxiliares para o Resumo Consolidado
                            df_bh_mov['Gerado / Crédito (h)'] = df_bh_mov['Horas Banco no Dia (h)'].apply(
                                lambda x: x if x > 0 else 0.0
                            )
                            df_bh_mov['Em Casa / Débito (h)'] = df_bh_mov['Horas Banco no Dia (h)'].apply(
                                lambda x: abs(x) if x < 0 else 0.0
                            )
                            df_bh_mov['descricao'] = df_bh_mov['descricao'].fillna("")
                            
                            # Aba 1: Extrato Detalhado Dia a Dia (com as colunas solicitadas)
                            df_bh_detalhe = df_bh_mov[[
                                'matricula', 'operador', 'data_registro', 'tipo',
                                'atividade', 'descricao', 'Horas Banco no Dia (h)',
                                'Saldo Agregado (h)'
                            ]].rename(columns={
                                'matricula': 'Matrícula',
                                'operador': 'Operador',
                                'data_registro': 'Data',
                                'tipo': 'Falta ou Atraso',
                                'atividade': 'Classificação da Ausência',
                                'descricao': 'Observações'
                            })
                            
                            # Aba 2: Resumo Consolidado por Colaborador
                            df_bh_resumo = df_bh_mov.groupby(['matricula', 'operador'], as_index=False).agg({
                                'Gerado / Crédito (h)': 'sum',
                                'Em Casa / Débito (h)': 'sum',
                                'Horas Banco no Dia (h)': 'sum'
                            }).rename(columns={
                                'matricula': 'Matrícula',
                                'operador': 'Operador',
                                'Horas Banco no Dia (h)': 'Saldo Líquido (h)'
                            })
                            
                            for col_num in ['Gerado / Crédito (h)', 'Em Casa / Débito (h)', 'Saldo Líquido (h)']:
                                df_bh_resumo[col_num] = df_bh_resumo[col_num].round(2)
                            
                            tot_gerado = round(df_bh_resumo['Gerado / Crédito (h)'].sum(), 2)
                            tot_em_casa = round(df_bh_resumo['Em Casa / Débito (h)'].sum(), 2)
                            tot_saldo = round(tot_gerado - tot_em_casa, 2)
                            
                            linha_total = pd.DataFrame([{
                                'Matrícula': 'TOTAL',
                                'Operador': 'GERAL DO PERÍODO',
                                'Gerado / Crédito (h)': tot_gerado,
                                'Em Casa / Débito (h)': tot_em_casa,
                                'Saldo Líquido (h)': tot_saldo
                            }])
                            df_bh_resumo = pd.concat([df_bh_resumo, linha_total], ignore_index=True)
                            
                            output_bh = io.BytesIO()
                            with pd.ExcelWriter(output_bh, engine='openpyxl') as writer:
                                df_bh_detalhe.to_excel(writer, index=False, sheet_name='Detalhado_BH')
                                df_bh_resumo.to_excel(writer, index=False, sheet_name='Resumo_BH')
                                
                                # Ajuste automático de largura das colunas nas duas abas
                                for sheet_name in writer.sheets:
                                    ws = writer.sheets[sheet_name]
                                    for col in ws.columns:
                                        max_len = max(len(str(cell.value or "")) for cell in col)
                                        ws.column_dimensions[col[0].column_letter].width = min(max_len + 4, 50)
                            
                            st.session_state['excel_bh_pronto'] = output_bh.getvalue()
                            st.session_state['excel_bh_nome'] = (
                                f"Extrato_BH_{nome_arq_colab}_{dt_ini_bh.strftime('%d%m%Y')}_a_{dt_fim_bh.strftime('%d%m%Y')}.xlsx"
                            )
                            st.session_state['resumo_bh_tela'] = (tot_gerado, tot_em_casa, tot_saldo)
                        else:
                            st.session_state.pop('excel_bh_pronto', None)
                            st.session_state.pop('resumo_bh_tela', None)
                            st.warning("Nenhuma movimentação encontrada neste período.")
                    else:
                        st.session_state.pop('excel_bh_pronto', None)
                        st.session_state.pop('resumo_bh_tela', None)
                        st.warning("Nenhum apontamento encontrado para os filtros selecionados.")
        
        if 'resumo_bh_tela' in st.session_state:
            g_h, c_h, s_h = st.session_state['resumo_bh_tela']
            st.caption(f"➕ **Gerado:** {g_h:.2f}h | 🏠 **Em Casa:** {c_h:.2f}h | ⚖️ **Saldo:** {s_h:+.2f}h")
            
        if 'excel_bh_pronto' in st.session_state:
            st.download_button(
                label="📥 Baixar Extrato BH (.xlsx)",
                data=st.session_state['excel_bh_pronto'],
                file_name=st.session_state['excel_bh_nome'],
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                use_container_width=True,
                key="dl_excel_bh_btn"
            )

# ==========================================
# 5. DETECÇÃO DE PAPEL (SECURITY RBAC)
# ==========================================
user_role = st.query_params.get("role", "admin").lower()

# ==========================================
# 6. NAVEGAÇÃO PRINCIPAL (MENU LATERAL)
# ==========================================
st.sidebar.markdown("---")

st.markdown("""
    <style>
    div[role="radiogroup"] { flex-direction: row; flex-wrap: wrap; gap: 10px; justify-content: center; }
    div[role="radiogroup"] > label { 
        background-color: #e9ecef; 
        padding: 8px 16px; 
        border-radius: 8px; 
        border: 1px solid #ced4da; 
        cursor: pointer;
    }
    div[role="radiogroup"] > label[data-checked="true"] { 
        background-color: #004a99; 
        border-color: #004a99;
    }
    div[role="radiogroup"] > label[data-checked="true"] p { color: white !important; }
    div[role="radiogroup"] > label > div:first-child { display: none; /* Esconde a bolinha */ }
    div[role="radiogroup"] > label p { font-weight: bold; margin: 0; }
    </style>
""", unsafe_allow_html=True)

menu_selecionado = st.radio(
    "Navegação", 
    [
        "📝 Lançamentos", 
        "📦 Materiais e Timeline", 
        "📋 Ordens de Produção",
        "📅 Planejamento de Carga",
        "📊 Dash. Projetos", 
        "👥 Dash. RH",
        "📊 Auditoria BOM vs Real", 
        "📑 Relatórios PDF Retrabalhos",
        "🔍 Manutenção"
    ],
    horizontal=True,
    label_visibility="collapsed"
)
st.markdown("---")

# ------------------------------------------
# ABA: LANÇAMENTO & AUDITORIA
# ------------------------------------------
if menu_selecionado == "📝 Lançamentos":
    if user_role == "viewer":
        st.error("🔒 Acesso Restrito - Modo de Visualização Gerencial (Apenas Leitura)")
    else:
        # --- ⚡ CORREÇÃO: GATILHO DE LIMPEZA DO FORMULÁRIO (No topo, antes de renderizar) ---
        if st.session_state.get('limpar_form_lancamento', False):
            st.session_state['colab_sel_box'] = "- Selecione -"
            st.session_state['tipo_ap_radio'] = "Produção Normal"
            st.session_state['so_sel_box'] = "- Selecione -"
            st.session_state['wo_sel_box'] = "Não Vinculada"
            st.session_state['unidade_sel_box'] = "Geral"
            st.session_state['obs_input'] = ""
            st.session_state['motivo_desvio_input'] = ""
            if 'linha_apontamento_box' in st.session_state:
                st.session_state['linha_apontamento_box'] = "- Selecione -"
            
            # Desliga o gatilho após limpar
            st.session_state['limpar_form_lancamento'] = False
        # -----------------------------------------------------------------------------------
        
        if 'data_lan_input' not in st.session_state:
            st.session_state.data_lan_input = date.today()
        
        if 'hf_input' not in st.session_state:
            d_init = st.session_state.data_lan_input
            _, _, hs_sq_init, hs_sex_init = obter_parametros_dia(conn, d_init)
            try:
                st.session_state.hf_input = datetime.strptime(hs_sex_init if d_init.weekday() == 4 else hs_sq_init, "%H:%M").time()
            except:
                st.session_state.hf_input = time(15,0) if d_init.weekday() == 4 else time(17,5)
                
        if 'hi_input' not in st.session_state:
            st.session_state.hi_input = time(7, 30)

        df_colab = pd.read_sql_query("SELECT matricula, nome, linha FROM colaboradores WHERE data_demissao IS NULL OR data_demissao = ''", engine)
        df_proj_so = pd.read_sql_query("SELECT DISTINCT so, customer FROM projetos", engine)
        df_erros = pd.read_sql_query("SELECT erro FROM tipos_erro", engine)
        df_causadores = pd.read_sql_query("SELECT causador FROM causadores_erro", engine)
        df_paradas = pd.read_sql_query("SELECT categoria FROM categorias_parada", engine)

        with st.container(border=True):
            col_top_left, col_top_right = st.columns([1, 2])
            
            with col_top_left:
                st.markdown("**👤 Identificação**")
                colab_sel = st.selectbox("Operador", ["- Selecione -"] + [f"{r['matricula']} - {r['nome']}" for _, r in df_colab.iterrows()], key="colab_sel_box")
                
                def on_date_change():
                    d = st.session_state.data_lan_input
                    _, _, hs_sq_cb, hs_sex_cb = obter_parametros_dia(conn, d)
                    try:
                        st.session_state.hf_input = datetime.strptime(hs_sex_cb if d.weekday() == 4 else hs_sq_cb, "%H:%M").time()
                    except:
                        st.session_state.hf_input = time(15,0) if d.weekday() == 4 else time(17,5)

                data_lan = st.date_input("Data do Apontamento", format="DD/MM/YYYY", key="data_lan_input", on_change=on_date_change)
                
            with col_top_right:
                auditoria_placeholder = st.empty()

        st.markdown("### 📝 Lançar Atividade")
        with st.container(border=True):
            tipo_ap = st.radio("Selecione o Tipo de Atividade:", ["Produção Normal", "Retrabalho", "Parada", "Falta/Atraso", "Atestado / Justificada"], horizontal=True, key="tipo_ap_radio")
            st.write("") 
            
            col1, col2 = st.columns(2)
            with col1:
                linha_colab = "N/A"
                # Extrai as linhas do RH e força a inclusão do Trabalho de Campo
                linhas_disponiveis = df_colab['linha'].dropna().unique().tolist()
                if "Trabalho de Campo" not in linhas_disponiveis:
                    linhas_disponiveis.append("Trabalho de Campo")
                linhas_disponiveis.sort() # Organiza por ordem alfabética para facilitar a busca
                
                if colab_sel != "- Selecione -":
                    mat_selecionada = colab_sel.split(" - ")[0]
                    resultado_linha = df_colab[df_colab['matricula'] == mat_selecionada]['linha'].iloc[0]
                    if pd.notna(resultado_linha) and str(resultado_linha).strip() != "":
                        linha_colab = resultado_linha

                # NOVO: Campo visível com KEY para permitir limpeza nativa
                linha_apontamento = st.selectbox(
                    "🏭 Linha de Atuação (Neste Apontamento)", 
                    options=["- Selecione -"] + linhas_disponiveis,
                    index=linhas_disponiveis.index(linha_colab) + 1 if linha_colab in linhas_disponiveis else 0,
                    help="O sistema sugere a linha de RH do operador, mas pode alterá-la caso ele esteja a cobrir outro setor.",
                    key="linha_apontamento_box"
                )

                if tipo_ap in ["Produção Normal", "Retrabalho", "Parada"]:
                    if tipo_ap == "Produção Normal":
                        df_so_ativas = pd.read_sql_query("SELECT DISTINCT so, customer FROM projetos WHERE UPPER(TRIM(status_producao)) != 'FINALIZADO' OR status_producao IS NULL", engine)
                        so_list = ["- Selecione -", "Geral (Sem SO Vinculada)"] + [f"{r['so']} - {r['customer']}" for _, r in df_so_ativas.iterrows()]
                    else:
                        so_list = ["- Selecione -", "Geral (Sem SO Vinculada)"] + [f"{r['so']} - {r['customer']}" for _, r in df_proj_so.iterrows()]
                    
                    so_sel_full = st.selectbox("Sales Order (SO) - Cliente", so_list, key="so_sel_box")
                    wo_list = ["Não Vinculada"]
                    so_id_db = "N/A"
                    cliente_val = "N/A"
                    res_wo = pd.DataFrame()
                    
                    if so_sel_full not in ["- Selecione -", "Geral (Sem SO Vinculada)"]:
                        partes_so = so_sel_full.split(" - ")
                        so_id_db = partes_so[0]
                        if len(partes_so) > 1:
                            cliente_val = partes_so[1].strip()
                        
                        if tipo_ap == "Produção Normal":
                            res_wo = pd.read_sql_query("SELECT wo, product_name, qtde FROM projetos WHERE so = %(so_id)s AND (UPPER(TRIM(status_producao)) != 'FINALIZADO' OR status_producao IS NULL)", engine, params={"so_id": so_id_db})
                        else:
                            res_wo = pd.read_sql_query("SELECT wo, product_name, qtde FROM projetos WHERE so = %(so_id)s", engine, params={"so_id": so_id_db})
                        
                        wo_list = ["Não Vinculada"] + [f"{r['wo']} - {r['product_name']}" for _, r in res_wo.iterrows()]
                        
                    wo_sel_full = st.selectbox("Work Order (WO) - Produto", wo_list, key="wo_sel_box")
                    wo_id_db = wo_sel_full.split(" - ")[0] if wo_sel_full != "Não Vinculada" else "N/A"
                    
                    prod_name_val = "N/A"
                    lista_unidades = ["Geral"]
                    
                    if wo_sel_full != "Não Vinculada" and not res_wo.empty:
                        filtro_wo = res_wo[res_wo['wo'] == wo_id_db]
                        if not filtro_wo.empty:
                            prod_name_val = filtro_wo['product_name'].iloc[0]
                            qtde_wo = filtro_wo['qtde'].iloc[0]
                            try:
                                qtde_int = int(qtde_wo)
                                if qtde_int > 0:
                                    lista_unidades = ["Geral"] + [f"Unidade {i}" for i in range(1, qtde_int + 1)]
                            except: pass
                    
                    unidade_sel = st.selectbox("Unidade / Item da Ordem", lista_unidades, key="unidade_sel_box")
                    
                    if tipo_ap == "Parada":
                        lista_paradas = df_paradas['categoria'].tolist() if not df_paradas.empty else ["- Cadastre Categorias -"]
                        atividade = st.selectbox("Categoria da Parada", lista_paradas, key="atividade_box_parada")
                    else:
                        atividade = linha_colab
                    
                else:
                    so_id_db, cliente_val, wo_sel_full, prod_name_val, unidade_sel = "N/A", "N/A", "N/A", "N/A", "N/A"
                    if tipo_ap == "Falta/Atraso":
                        atividade = st.selectbox("Classificação da Ausência", ["Falta / Atraso Não Justificado", "Banco de Horas", "Declaração Médica"], key="atividade_box_falta")
                    else:
                        atividade = "Atestado / Justificada"

            with col2:
                t_c1, t_c2 = st.columns(2)
                hi = t_c1.time_input("Hora Início", step=60, key="hi_input")
                hf = t_c2.time_input("Hora Fim", step=60, key="hf_input")
                
                net_h = calcular_horas_uteis_puras(hi, hf, data_lan)
                
                if tipo_ap in ["Produção Normal", "Retrabalho", "Parada"]:
                    st.info(f"Duração Líquida do Apontamento: {net_h:.2f}h")
                    
                    if tipo_ap == "Retrabalho":
                        t_erro = st.selectbox("Tipo do Erro", df_erros['erro'].tolist() if not df_erros.empty else ["- Cadastre Erros na Manutenção -"], key="t_erro_box")
                        c_erro = st.selectbox("Causador", df_causadores['causador'].tolist() if not df_causadores.empty else ["- Cadastre Causadores na Manutenção -"], key="c_erro_box")
                        foto_antes = st.file_uploader("Foto ANTES (Obrigatório)", type=["png", "jpg", "jpeg"], key="foto_uploader_antes")
                        foto_depois = st.file_uploader("Foto DEPOIS (Obrigatório)", type=["png", "jpg", "jpeg"], key="foto_uploader_depois")
                    else:
                        t_erro, c_erro, foto_antes, foto_depois = "N/A", "N/A", None, None
                else:
                    st.warning(f"Horas Classificadas ({tipo_ap}): {net_h:.2f}h")
                    t_erro, c_erro, foto_antes, foto_depois = "N/A", "N/A", None, None

            obs = st.text_area(f"Observações {'(Obrigatório)' if tipo_ap in ['Retrabalho', 'Parada'] else '(Opcional)'}", key="obs_input")
            
            fora_do_plano = False
            motivo_desvio = ""
            
            if colab_sel != "- Selecione -" and tipo_ap == "Produção Normal":
                mat_eval = colab_sel.split(" - ")[0]
                data_iso_eval = data_lan.strftime("%Y-%m-%d")
                
                if 'wo_sel_full' in locals() and wo_sel_full not in ["- Selecione -", "Não Vinculada", "N/A"]:
                    wo_eval = wo_sel_full.split(" - ")[0]
                    cursor.execute("SELECT COUNT(*) FROM planejamento WHERE matricula=%s AND data_planejada=%s AND wo=%s", (mat_eval, data_iso_eval, wo_eval))
                    check_plan = cursor.fetchone()[0]
                    
                    if check_plan == 0:
                        fora_do_plano = True
                        st.warning("⚠️ **Aviso de PCP:** Esta Ordem de Produção (WO) não está no seu planejamento (Gantt) para hoje.")
                        motivo_desvio = st.text_input("Justificativa para Apontamento Extra-Plano (Obrigatório):", key="motivo_desvio_input")

            if st.button("💾 SALVAR APONTAMENTO", type="primary", use_container_width=True):
                if colab_sel == "- Selecione -":
                    st.error("❌ Selecione um operador.")
                else:
                    mat_validar = colab_sel.split(" - ")[0]
                    data_iso = data_lan.strftime("%Y-%m-%d")
                    data_br = data_lan.strftime("%d/%m/%Y")
                    
                    cursor.execute("SELECT 1 FROM ferias_colaboradores WHERE matricula = %s AND %s BETWEEN data_inicio AND data_fim", (mat_validar, data_iso))
                    em_ferias = cursor.fetchone()
                    
                    if em_ferias:
                        st.error(f"❌ BLOQUEIO: O operador {colab_sel} encontra-se em FÉRIAS na data {data_br}.")
                    elif tipo_ap == "Parada" and atividade == "- Cadastre Categorias -":
                        st.error("❌ Cadastre as categorias de parada primeiro.")
                    elif tipo_ap == "Retrabalho" and (not obs or not foto_antes or not foto_depois):
                        st.error("❌ As fotos (Antes e Depois) e a Observação são OBRIGATÓRIAS para registrar Retrabalho.")
                    elif tipo_ap == "Parada" and not obs:
                        st.error("❌ A Observação (motivo) é OBRIGATÓRIA para registrar uma Parada.")
                    elif tipo_ap in ["Produção Normal", "Retrabalho"] and so_id_db == "N/A":
                        st.error("❌ Selecione uma SO válida (Se for parada genérica, use 'Geral (Sem SO Vinculada)').")
                    elif fora_do_plano and not motivo_desvio.strip():
                        st.error("❌ Como esta Ordem não foi planejada pelo PCP para você hoje, a Justificativa é OBRIGATÓRIA.")
                    else:
                        wo_id_db = wo_sel_full.split(" - ")[0] if " - " in wo_sel_full else wo_sel_full
                        path_f_antes, path_f_depois = "", ""
                        
                        if tipo_ap == "Retrabalho" and foto_antes and foto_depois:
                            timestamp = datetime.now().strftime('%Y%m%d%H%M%S')
                            nome_antes = f"{timestamp}_{so_id_db}_ANTES.jpg"
                            nome_depois = f"{timestamp}_{so_id_db}_DEPOIS.jpg"
                            
                            # --- FUNÇÃO INTERNA DE COMPRESSÃO DE IMAGEM ---
                            def comprimir_foto(upload_file):
                                img = Image.open(upload_file)
                                if img.mode != 'RGB': img = img.convert('RGB')
                                img.thumbnail((1024, 1024), Image.Resampling.LANCZOS) # Reduz resolução mantendo proporção
                                output = io.BytesIO()
                                img.save(output, format='JPEG', quality=75, optimize=True) # Comprime qualidade para 75%
                                return output.getvalue()
                            # ----------------------------------------------
                            
                            # Faz a compressão antes do upload
                            bytes_antes = comprimir_foto(foto_antes)
                            bytes_depois = comprimir_foto(foto_depois)
                            
                            # Envia os bytes comprimidos para o Supabase
                            supabase_client.storage.from_("fotos_retrabalho").upload(
                                file=bytes_antes, 
                                path=nome_antes, 
                                file_options={"content-type": "image/jpeg"}
                            )
                            
                            supabase_client.storage.from_("fotos_retrabalho").upload(
                                file=bytes_depois, 
                                path=nome_depois, 
                                file_options={"content-type": "image/jpeg"}
                            )
                            
                            path_f_antes = supabase_client.storage.from_("fotos_retrabalho").get_public_url(nome_antes)
                            path_f_depois = supabase_client.storage.from_("fotos_retrabalho").get_public_url(nome_depois)
                        
                        if fora_do_plano:
                            obs = f"{obs}\n[⚠️ DESVIO PCP]: {motivo_desvio}".strip()
                        
                        resolver_sobreposicoes(conn, mat_validar, data_br, hi, hf, data_lan)
                        
                        linha_salvar = linha_apontamento if linha_apontamento != "- Selecione -" else linha_colab
                        cursor.execute('''INSERT INTO apontamentos (data_registro, matricula, operador, linha, so, customer, wo, product_name, unidade, atividade, tipo, tipo_erro, causador_erro, hora_inicio, hora_fim, horas_normais, he_50, he_100, saldo_bh, descricao, foto_path, foto_depois_path) 
                                          VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,0,0,0,0,%s,%s,%s)''',
                                       (data_br, mat_validar, colab_sel.split(" - ")[1], linha_salvar, so_id_db, cliente_val, wo_id_db, prod_name_val, unidade_sel, atividade, tipo_ap, t_erro, c_erro, str(hi), str(hf), obs, path_f_antes, path_f_depois))
                        conn.commit()
                        
                        if data_lan.weekday() == 5:
                            if not verificar_sabado_consecutivo(mat_validar, data_br):
                                registrar_evento_banco(mat_validar, data_br, round(net_h, 2), "CREDITO", "Sábado Trabalhado (Pimeiro do Ciclo)")
                        if tipo_ap == "Falta/Atraso" and atividade == "Banco de Horas":
                            registrar_evento_banco(mat_validar, data_br, -round(net_h, 2), "DEBITO", "Saída Antecipada / Folga")
                        
                        recalcular_dia(conn, mat_validar, data_br)
                        st.success("✔️ Apontamento registrado! Carga horária e Banco de Horas atualizados.")
                        
                        time_sys.sleep(1.5)
                        
                        # Aciona a rotina segura de limpeza de formulário
                        st.session_state['limpar_form_lancamento'] = True
                        st.rerun()

        # ==========================================
        # POPULANDO A AUDITORIA DIÁRIA NO TOPO DA TELA
        # ==========================================
        with auditoria_placeholder.container():
            if colab_sel != "- Selecione -":
                data_br_auditoria = data_lan.strftime("%d/%m/%Y")
                st.markdown(f"**🔎 Auditoria Diária ({data_br_auditoria})**")
                
                carga_sq_auditoria, carga_sx_auditoria, _, _ = obter_parametros_dia(conn, data_lan)
                
                if data_lan.weekday() <= 3: meta_h = carga_sq_auditoria 
                elif data_lan.weekday() == 4: meta_h = carga_sx_auditoria
                else: meta_h = 0.0

                mat_auditoria = colab_sel.split(" - ")[0]
                df_auditoria = pd.read_sql_query("SELECT hora_inicio, hora_fim, atividade, tipo, horas_normais, he_50, he_100, saldo_bh FROM apontamentos WHERE matricula = %(mat)s AND data_registro = %(dt)s ORDER BY hora_inicio", engine, params={"mat": mat_auditoria, "dt": data_br_auditoria})
                
                total_lancado = df_auditoria['horas_normais'].sum() + df_auditoria['he_50'].sum() + df_auditoria['he_100'].sum()
                saldo_bh_dia = df_auditoria['saldo_bh'].sum()
                saldo_produtividade = total_lancado - meta_h

                col_m1, col_m2, col_m3, col_m4 = st.columns(4)
                col_m1.metric("Meta", f"{meta_h:.2f}h")
                col_m2.metric("Lançado", f"{total_lancado:.2f}h")
                col_m3.metric("Produtividade", f"{saldo_produtividade:.2f}h", delta=round(saldo_produtividade, 2))
                col_m4.metric("Extrato BH (Dia)", f"{saldo_bh_dia:.2f}h", delta=round(saldo_bh_dia, 2), delta_color="normal" if saldo_bh_dia >= 0 else "inverse")

                if not df_auditoria.empty:
                    df_auditoria = df_auditoria.rename(columns={
                        "hora_inicio": "Início", "hora_fim": "Fim", "atividade": "Atividade", 
                        "tipo": "Tipo", "horas_normais": "Normal", "he_50": "HE50", "he_100": "HE100", "saldo_bh": "Banco (h)"
                    })
                    st.dataframe(df_auditoria, width="stretch", height=145)
                else:
                    st.info("Nenhum lançamento efetuado nesta data.")
            else:
                st.info("👈 Selecione um operador à esquerda para visualizar sua auditoria.")

        # ==========================================
        # PAINEL DE GESTÃO DE APONTAMENTOS (Universal para Todos os Tipos)
        # ==========================================
        st.markdown("---")
        st.markdown("### 🛠️ Gerenciar / Corrigir Apontamentos")
        with st.expander("Clique aqui para corrigir horários, descrições ou classificações", expanded=False):
            st.caption("Dica: Selecione o apontamento abaixo para atualizar horários, categorias de parada, erros, causadores ou observações.")
            data_edit = st.date_input("1. Selecione a data do apontamento:", date.today(), format="DD/MM/YYYY", key="data_edit_apont")
            data_br_edit = data_edit.strftime("%d/%m/%Y")
            
            df_apont_edit = pd.read_sql_query("SELECT id, matricula, operador, hora_inicio, hora_fim, tipo, atividade, wo, descricao, tipo_erro, causador_erro FROM apontamentos WHERE data_registro = %(dt)s", engine, params={"dt": data_br_edit})
            
            if not df_apont_edit.empty:
                lista_apont = ["- Selecione -"] + [f"ID {r['id']} | {r['operador']} | {r['hora_inicio']} às {r['hora_fim']} | {r['tipo']}" for _, r in df_apont_edit.iterrows()]
                apont_sel = st.selectbox("2. Selecione o apontamento que deseja corrigir:", lista_apont, key="apont_sel_edit")
                
                if apont_sel != "- Selecione -":
                    id_apont = str(apont_sel.split(" | ")[0].replace("ID ", "")).strip()
                    filtro_ap = df_apont_edit[df_apont_edit['id'].astype(str) == id_apont]
                    
                    if not filtro_ap.empty:
                        row_apont = filtro_ap.iloc[0]
                        st.info(f"**Detalhes Atuais:**\n\n**WO:** {row_apont['wo']} | **Tipo:** {row_apont['tipo']}")
                        
                        c_e1, c_e2 = st.columns(2)
                        try:
                            hi_edit_val = datetime.strptime(row_apont['hora_inicio'], "%H:%M:%S").time()
                        except:
                            hi_edit_val = datetime.strptime(row_apont['hora_inicio'], "%H:%M").time()
                        
                        try:
                            hf_edit_val = datetime.strptime(row_apont['hora_fim'], "%H:%M:%S").time()
                        except:
                            hf_edit_val = datetime.strptime(row_apont['hora_fim'], "%H:%M").time()

                        hi_edit = c_e1.time_input("Nova Hora de Início", value=hi_edit_val, step=60, key="hi_edit")
                        hf_edit = c_e2.time_input("Nova Hora de Fim", value=hf_edit_val, step=60, key="hf_edit")
                        
                        # Variáveis auxiliares para alteração
                        novo_tipo_erro = row_apont['tipo_erro']
                        novo_causador = row_apont['causador_erro']
                        nova_atividade = row_apont['atividade']
                        
                        # --- TRATAMENTO INTELIGENTE CONFORME O TIPO DE APONTAMENTO ---
                        if row_apont['tipo'] == 'Retrabalho':
                            df_erros_ed = pd.read_sql_query("SELECT erro FROM tipos_erro", engine)
                            df_causadores_ed = pd.read_sql_query("SELECT causador FROM causadores_erro", engine)
                            
                            lista_erros_db = df_erros_ed['erro'].tolist() if not df_erros_ed.empty else ["Nenhum cadastrado"]
                            lista_caus_db = df_causadores_ed['causador'].tolist() if not df_causadores_ed.empty else ["Nenhum cadastrado"]
                            
                            idx_err = lista_erros_db.index(row_apont['tipo_erro']) if row_apont['tipo_erro'] in lista_erros_db else 0
                            idx_cau = lista_caus_db.index(row_apont['causador_erro']) if row_apont['causador_erro'] in lista_caus_db else 0
                            
                            ce_err, ce_cau = st.columns(2)
                            novo_tipo_erro = ce_err.selectbox("Editar Tipo de Erro", lista_erros_db, index=idx_err, key="edit_tipo_erro")
                            novo_causador = ce_cau.selectbox("Editar Causador", lista_caus_db, index=idx_cau, key="edit_causador")
                            
                        elif row_apont['tipo'] == 'Parada':
                            df_paradas_ed = pd.read_sql_query("SELECT categoria FROM categorias_parada", engine)
                            lista_paradas_db = df_paradas_ed['categoria'].tolist() if not df_paradas_ed.empty else ["Nenhuma cadastrada"]
                            
                            idx_par = lista_paradas_db.index(row_apont['atividade']) if row_apont['atividade'] in lista_paradas_db else 0
                            nova_atividade = st.selectbox("Editar Categoria da Parada", lista_paradas_db, index=idx_par, key="edit_cat_parada")
                        # -------------------------------------------------------------

                        desc_atual = row_apont['descricao'] if pd.notna(row_apont['descricao']) else ""
                        nova_obs = st.text_area("Editar Observação / Descrição", value=desc_atual, key="obs_edit_apont")
                        
                        st.write("")
                        c_btn_e1, c_btn_e2 = st.columns([1, 1])
                        
                        if c_btn_e1.button("💾 Salvar Alterações", type="primary", use_container_width=True):
                            # Atualiza a Query gravando todas as variações possíveis
                            cursor.execute(
                                "UPDATE apontamentos SET hora_inicio=%s, hora_fim=%s, descricao=%s, tipo_erro=%s, causador_erro=%s, atividade=%s WHERE id=%s", 
                                (str(hi_edit), str(hf_edit), nova_obs, novo_tipo_erro, novo_causador, nova_atividade, id_apont)
                            )
                            conn.commit()
                            recalcular_dia(conn, row_apont['matricula'], data_br_edit)
                            st.success("✔️ Apontamento atualizado com sucesso!")
                            time_sys.sleep(1.5)
                            st.rerun()
                            
                        if c_btn_e2.button("🗑️ Excluir Apontamento", use_container_width=True):
                            cursor.execute("DELETE FROM apontamentos WHERE id=%s", (id_apont,))
                            conn.commit()
                            recalcular_dia(conn, row_apont['matricula'], data_br_edit)
                            st.success("✔️ Apontamento excluído da base e auditoria reprocessada!")
                            time_sys.sleep(1.5)
                            st.rerun()
                            
                    else:
                        st.error("Apontamento não encontrado no banco de dados.")
            else:
                st.info("Nenhum apontamento registrado na data selecionada.")
                
# ------------------------------------------
# ABA: DASHBOARD PROJETOS E PRODUÇÃO
# ------------------------------------------
elif menu_selecionado == "📊 Dash. Projetos":
    st.markdown("## 📊 Painel de Indicadores de Projetos")
    
    st.markdown("### ⏱️ Rentabilidade Geral do Projeto: Horas Consumidas vs Vendidas")
    df_so_dash = pd.read_sql_query("SELECT so, customer, SUM(horas_vendidas) as total_vendido FROM projetos GROUP BY so, customer", engine)
    
    if not df_so_dash.empty:
        so_dash_sel = st.selectbox("Selecione a Ordem de Venda (SO):", [f"{r['so']} - {r['customer']}" for _, r in df_so_dash.iterrows()])
        so_dash_clean = so_dash_sel.split(" - ")[0]
        
        vendidas = df_so_dash[df_so_dash['so'] == so_dash_clean]['total_vendido'].iloc[0] or 0.0
        
        df_cons = pd.read_sql_query("""
            SELECT tipo, SUM(horas_normais + he_50 + he_100) as consumido 
            FROM apontamentos 
            WHERE so=%(so_dash)s AND tipo IN ('Produção Normal', 'Retrabalho', 'Parada')
            GROUP BY tipo
        """, engine, params={"so_dash": so_dash_clean})
        
        consumo_prod = df_cons[df_cons['tipo'] == 'Produção Normal']['consumido'].sum() if not df_cons.empty else 0.0
        consumo_ret = df_cons[df_cons['tipo'] == 'Retrabalho']['consumido'].sum() if not df_cons.empty else 0.0
        consumo_par = df_cons[df_cons['tipo'] == 'Parada']['consumido'].sum() if not df_cons.empty else 0.0
        consumo_perdas = consumo_ret + consumo_par
        
        total_consumido = consumo_prod + consumo_perdas
        saldo_restante = vendidas - total_consumido
        
        percentual_uso = (total_consumido / vendidas * 100) if vendidas > 0 else 0.0
        perc_prod_orc = (consumo_prod / vendidas * 100) if vendidas > 0 else 0.0
        
        perc_prod_interno = (consumo_prod / total_consumido * 100) if total_consumido > 0 else 0.0
        perc_perd_interno = (consumo_perdas / total_consumido * 100) if total_consumido > 0 else 0.0
        
        col_g1a, col_g1b, col_g2 = st.columns([1, 1, 2])
        
        with col_g1a:
            st.write("")
            st.markdown(f"<p style='margin-bottom:0px; color:#555;'>Orçamento Vendido</p><h3 style='margin-top:0px;'>{vendidas:.2f}h</h3>", unsafe_allow_html=True)
            st.markdown(f"<p style='margin-bottom:0px; color:#555;'>Total Consumido</p><h3 style='margin-top:0px;'>{total_consumido:.2f}h</h3>", unsafe_allow_html=True)
            
            cor_saldo = "#dc3545" if saldo_restante < 0 else "#28a745"
            st.markdown(f"<p style='margin-bottom:0px; color:#555;'>Saldo (Gordura)</p><h3 style='margin-top:0px; color:{cor_saldo};'>{saldo_restante:.2f}h</h3>", unsafe_allow_html=True)

        with col_g1b:
            st.write("")
            st.markdown(f"<p style='margin-bottom:0px; color:#555; font-weight:bold;'>Detalhe do Consumo:</p>", unsafe_allow_html=True)
            st.write("")
            st.markdown(f"<div style='border-left: 5px solid #004a99; padding-left: 10px; margin-bottom: 15px;'><span style='color:#555;'>Produção (Útil)</span><br><span style='font-size:22px; font-weight:bold; color:#004a99;'>{consumo_prod:.2f}h</span></div>", unsafe_allow_html=True)
            st.markdown(f"<div style='border-left: 5px solid #dc3545; padding-left: 10px;'><span style='color:#555;'>Retrabalho / Parada</span><br><span style='font-size:22px; font-weight:bold; color:#dc3545;'>{consumo_perdas:.2f}h</span></div>", unsafe_allow_html=True)
        
        with col_g2:
            if vendidas > 0:
                val_gauge_main = percentual_uso
                val_step_main = perc_prod_orc
                sufixo_main = "%"
                max_g_main = max(120, val_gauge_main + 10)
                titulo_main = "Análise de Horas"
                cor_num_main = "#333"
            else:
                val_gauge_main = total_consumido
                val_step_main = consumo_prod
                sufixo_main = "h" if total_consumido > 0 else "%"
                max_g_main = max(10, total_consumido * 1.5) if total_consumido > 0 else 100
                titulo_main = "<span style='color:#dc3545;'>⚠️ Custo Não Previsto</span>" if total_consumido > 0 else "Análise de Horas"
                cor_num_main = "#dc3545" if total_consumido > 0 else "#333"
                
            fig_gauge = go.Figure(go.Indicator(
                mode = "gauge+number",
                value = val_gauge_main,
                number = {'suffix': sufixo_main, 'font': {'size': 50, 'color': cor_num_main}}, 
                title = {'text': titulo_main, 'font': {'size': 18, 'color': '#333'}},
                gauge = {
                    'axis': {'range': [0, max_g_main], 'tickwidth': 1, 'tickcolor': "darkblue"},
                    'bar': {'color': "rgba(0,0,0,0)", 'thickness': 0}, 
                    'bgcolor': "#e9ecef", 
                    'steps': [
                        {'range': [0, val_step_main], 'color': "#004a99"}, 
                        {'range': [val_step_main, val_gauge_main], 'color': "#dc3545"}  
                    ],
                    'threshold': {
                        'line': {'color': "black", 'width': 4},
                        'thickness': 0.75,
                        'value': 100 if vendidas > 0 else 0 
                    }
                }
            ))
            
            fig_gauge.update_layout(height=300, margin=dict(l=30, r=30, t=40, b=10))
            st.plotly_chart(fig_gauge, width="stretch", config={'displayModeBar': False}, key="gauge_main_proj")
            
            st.markdown(f"""
            <div style='text-align: center; font-size: 14px; margin-top: -10px;'>
                <span style='color:#004a99; font-weight:bold;'>■ Produção (Útil): {perc_prod_interno:.1f}%</span> 
                &nbsp;&nbsp;&nbsp; 
                <span style='color:#dc3545; font-weight:bold;'>■ Retrabalho/Parada: {perc_perd_interno:.1f}%</span>
            </div>
            """, unsafe_allow_html=True)

    st.markdown("---")
    
    st.markdown("### 🏭 Rentabilidade por Setor (Linha de Produção)")
    
    df_linhas_ven = pd.read_sql_query("SELECT linha, SUM(horas_vendidas) as vendidas FROM projetos WHERE so = %(so)s AND linha IS NOT NULL AND TRIM(linha) != '' AND linha != 'None' GROUP BY linha", engine, params={"so": so_dash_clean})
    df_linhas_cons = pd.read_sql_query("""
        SELECT COALESCE(a.linha, c.linha) as linha, 
               SUM(CASE WHEN a.tipo = 'Produção Normal' THEN a.horas_normais + a.he_50 + a.he_100 ELSE 0 END) as consumo_prod,
               SUM(CASE WHEN a.tipo IN ('Retrabalho', 'Parada') THEN a.horas_normais + a.he_50 + a.he_100 ELSE 0 END) as consumo_perdas
        FROM apontamentos a 
        LEFT JOIN colaboradores c ON a.matricula = c.matricula
        WHERE a.so = %(so)s AND a.tipo IN ('Produção Normal', 'Retrabalho', 'Parada') 
        AND COALESCE(a.linha, c.linha) IS NOT NULL AND TRIM(COALESCE(a.linha, c.linha)) != '' AND COALESCE(a.linha, c.linha) != 'None'
        GROUP BY COALESCE(a.linha, c.linha)
    """, engine, params={"so": so_dash_clean})
    
    if not df_linhas_ven.empty:
        df_linhas = pd.merge(df_linhas_ven, df_linhas_cons, on='linha', how='outer').fillna(0)
        
        cols_linhas = st.columns(3)
        idx = 0
        for _, row_l in df_linhas.iterrows():
            l_nome = row_l['linha']
            l_ven = row_l['vendidas']
            l_prod = row_l['consumo_prod']
            l_perd = row_l['consumo_perdas']
            l_cons = l_prod + l_perd
            
            if l_ven > 0:
                val_gauge_l = (l_cons / l_ven * 100)
                val_step_l = (l_prod / l_ven * 100)
                sufixo_l = "%"
                max_g_l = max(120, val_gauge_l + 10)
                cor_num_l = "#333"
                titulo_l = f"<h4 style='text-align: center; color: #333; margin-bottom: 0px;'>{l_nome}</h4>"
            else:
                val_gauge_l = l_cons
                val_step_l = l_prod
                sufixo_l = "h" if l_cons > 0 else "%"
                max_g_l = max(10, l_cons * 1.5) if l_cons > 0 else 100
                cor_num_l = "#dc3545" if l_cons > 0 else "#333"
                alerta = " <span style='color:#dc3545; font-size:14px;'><br>(⚠️ Extra)</span>" if l_cons > 0 else ""
                titulo_l = f"<h4 style='text-align: center; color: #333; margin-bottom: 0px;'>{l_nome}{alerta}</h4>"
            
            perc_prod_int_l = (l_prod / l_cons * 100) if l_cons > 0 else 0.0
            perc_perd_int_l = (l_perd / l_cons * 100) if l_cons > 0 else 0.0
            
            with cols_linhas[idx % 3]:
                st.markdown(titulo_l, unsafe_allow_html=True)
                st.markdown(f"<p style='text-align: center; font-size:14px; color:gray; margin-top: 0px;'>Orçamento: {l_ven:.0f}h | Consumo: {l_cons:.0f}h</p>", unsafe_allow_html=True)
                
                fig_l = go.Figure(go.Indicator(
                    mode = "gauge+number",
                    value = val_gauge_l,
                    number = {'suffix': sufixo_l, 'font': {'size': 35, 'color': cor_num_l}}, 
                    gauge = {
                        'axis': {'range': [0, max_g_l], 'tickwidth': 1, 'tickcolor': "darkblue"},
                        'bar': {'color': "rgba(0,0,0,0)", 'thickness': 0},
                        'bgcolor': "#e9ecef",
                        'steps': [
                            {'range': [0, val_step_l], 'color': "#004a99"},
                            {'range': [val_step_l, val_gauge_l], 'color': "#dc3545"}
                        ],
                        'threshold': {'line': {'color': "black", 'width': 3}, 'thickness': 0.75, 'value': 100 if l_ven > 0 else 0}
                    }
                ))
                fig_l.update_layout(height=200, margin=dict(l=20, r=20, t=20, b=10))
                
                st.plotly_chart(fig_l, width="stretch", config={'displayModeBar': False}, key=f"gauge_linha_{idx}")
                st.markdown(f"""
                <div style='text-align: center; font-size: 12px; margin-top: -15px; margin-bottom: 20px;'>
                    <span style='color:#004a99; font-weight:bold;'>■ Prod: {perc_prod_int_l:.1f}%</span> 
                    &nbsp; 
                    <span style='color:#dc3545; font-weight:bold;'>■ Perdas: {perc_perd_int_l:.1f}%</span>
                </div>
                """, unsafe_allow_html=True)
                
            idx += 1
    else:
        st.info("Não há horas cadastradas e consumidas por linha de produção para este projeto específico.")

    st.markdown("---")

    st.markdown("### 📑 Extrato Detalhado do Projeto (Kardex de Horas)")
    st.write("Auditoria completa: Verifique quem apontou, quando, qual a WO e se houve apontamento de perdas/retrabalhos.")

    with st.expander(f"Ver / Exportar Histórico de Apontamentos - {so_dash_sel}", expanded=False):
        df_kardex = pd.read_sql_query("""
            SELECT data_registro, operador, wo, unidade, atividade, linha, tipo, tipo_erro, causador_erro,
                   (horas_normais + he_50 + he_100) AS res_h, descricao
            FROM apontamentos
            WHERE so = %(so)s
            ORDER BY SUBSTRING(data_registro FROM 7 FOR 4) || SUBSTRING(data_registro FROM 4 FOR 2) || SUBSTRING(data_registro FROM 1 FOR 2) DESC, hora_inicio DESC
        """, engine, params={"so": so_dash_clean})

        if not df_kardex.empty:
            cols_map_kardex = {
                'data_registro': 'Data',
                'operador': 'Operador',
                'wo': 'Work Order (WO)',
                'unidade': 'Unidade',
                'atividade': 'Atividade / Setor',
                'linha': 'Linha de Atuação', # <--- NOVA COLUNA AQUI
                'tipo': 'Tipo de Apontamento',
                'tipo_erro': 'Tipo de Erro',
                'causador_erro': 'Causador',
                'res_h': 'Total Horas (h)',
                'descricao': 'Observações'
            }
            df_kardex = df_kardex.rename(columns=cols_map_kardex)
            st.dataframe(df_kardex, width="stretch")

            output_kardex = io.BytesIO()
            with pd.ExcelWriter(output_kardex, engine='openpyxl') as writer:
                df_kardex.to_excel(writer, index=False, sheet_name='Kardex_Projeto')

            st.download_button(
                label=f"📥 Baixar Kardex em Excel (.xlsx)",
                data=output_kardex.getvalue(),
                file_name=f"Kardex_Projeto_{so_dash_clean}_{date.today().strftime('%Y%m%d')}.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                width="stretch"
            )
        else:
            st.info("Nenhum apontamento encontrado para este projeto.")


# ------------------------------------------
# ABA: DASHBOARD RH (RECURSOS HUMANOS)
# ------------------------------------------
elif menu_selecionado == "👥 Dash. RH":
    if user_role == "viewer":
        st.error("🔒 Acesso Restrito - Modo de Visualização Gerencial (Apenas Leitura)")
    else:
        st.markdown("## 👥 Painel de Recursos Humanos")
        
        st.markdown("### 🕒 Acompanhamento Diário de Ponto (Saldo de Horas)")
        
        df_lucy_check_rh = pd.read_sql_query("SELECT lucy_month, MIN(start_date) as start_date, MAX(end_date) as end_date FROM calendario_lucy GROUP BY lucy_month ORDER BY MIN(start_date) DESC", engine)
        
        if not df_lucy_check_rh.empty and df_lucy_check_rh['lucy_month'].iloc[0] is not None:
            meses_lucy = [f"{r['lucy_month']} (De {pd.to_datetime(r['start_date']).strftime('%d/%m/%Y')} a {pd.to_datetime(r['end_date']).strftime('%d/%m/%Y')})" for _, r in df_lucy_check_rh.iterrows()]
            
            # --- NOVO: Lógica para encontrar o índice do mês atual ---
            hoje_data = date.today()
            idx_atual = 0
            for i, r in df_lucy_check_rh.iterrows():
                d_ini = pd.to_datetime(r['start_date']).date()
                d_fim = pd.to_datetime(r['end_date']).date()
                if d_ini <= hoje_data <= d_fim:
                    idx_atual = i
                    break
            # ---------------------------------------------------------
            
            mes_escolhido_rh = st.selectbox("Selecione o Mês Fiscal Lucy:", meses_lucy, index=idx_atual)
            idx_sel = meses_lucy.index(mes_escolhido_rh)
            data_ini_rh = pd.to_datetime(df_lucy_check_rh['start_date'].iloc[idx_sel]).date()
            data_fim_rh = pd.to_datetime(df_lucy_check_rh['end_date'].iloc[idx_sel]).date()
            titulo_mes = df_lucy_check_rh['lucy_month'].iloc[idx_sel]
        else:
            hoje_rh = datetime.now()
            data_ini_rh = hoje_rh.date().replace(day=1)
            _, num_days = calendar.monthrange(hoje_rh.year, hoje_rh.month)
            data_fim_rh = hoje_rh.date().replace(day=num_days)
            titulo_mes = data_ini_rh.strftime("%m/%Y")
            st.info("Sem calendário Lucy cadastrado. Usando mês civil atual.")

        if 'titulo_mes' in locals():
            st.write(f"Competência de Análise: **{titulo_mes}**")

        dias_mes = [data_ini_rh + timedelta(days=i) for i in range((data_fim_rh - data_ini_rh).days + 1)]
        
        cursor.execute("SELECT data FROM feriados")
        feriados_bd = [r[0] for r in cursor.fetchall()]
        
        df_colab_rh = pd.read_sql_query("SELECT matricula, nome, linha, data_admissao, data_demissao FROM colaboradores", engine)
        df_ferias_rh = pd.read_sql_query("SELECT matricula, data_inicio, data_fim FROM ferias_colaboradores", engine)
        
        df_ap_all = pd.read_sql_query(
            "SELECT matricula, operador, data_registro, tipo, atividade, horas_normais, he_50, he_100, saldo_bh FROM apontamentos",
            engine
        )
        df_ap_all['data_dt'] = pd.to_datetime(df_ap_all['data_registro'], format='%d/%m/%Y', errors='coerce')
        df_ap_rh = df_ap_all[(df_ap_all['data_dt'].dt.date >= data_ini_rh) & (df_ap_all['data_dt'].dt.date <= data_fim_rh)].copy()
        
        # --- CORREÇÃO: FALTA LANÇADA FECHA O APONTAMENTO DO DIA ---
        def get_horas_efetivas_dia(r):
            # 1. Banco de Horas
            if 'Banco de Horas' in str(r['atividade']):
                h_norm = float(r['horas_normais'] or 0)
                return h_norm if h_norm > 0 else abs(float(r['saldo_bh'] or 0))
            # 2. Atestado, Declaração ou Falta/Atraso já lançados no sistema
            elif r['tipo'] in ['Atestado / Justificada', 'Falta/Atraso'] or 'Declaração Médica' in str(r['atividade']):
                return float(r['horas_normais'] or 0)
            # 3. Dias Normais de Trabalho
            else:
                h_norm = float(r['horas_normais'] or 0)
                he_50 = float(r['he_50'] or 0)
                he_100 = float(r['he_100'] or 0)
                bh_credito = max(0, float(r['saldo_bh'] or 0))
                return h_norm + he_50 + he_100 + bh_credito

        df_ap_rh['total_horas'] = df_ap_rh.apply(get_horas_efetivas_dia, axis=1)
        df_ap_rh['mat_clean'] = df_ap_rh['matricula'].astype(str).str.strip()
        
        apont_dict = {}
        for _, r in df_ap_rh.groupby(['mat_clean', 'data_registro'])['total_horas'].sum().reset_index().iterrows():
            apont_dict[(r['mat_clean'], r['data_registro'])] = r['total_horas']
        
        df_params = pd.read_sql_query("SELECT data_inicio, data_fim, carga_seg_qui, carga_sexta FROM parametros_jornada ORDER BY data_inicio DESC", engine)

        def get_carga_rapida(data_ref):
            d_str = data_ref.strftime('%Y-%m-%d')
            for _, r in df_params.iterrows():
                d_ini = r['data_inicio']
                d_fim = r['data_fim']
                if d_ini <= d_str and (pd.isna(d_fim) or d_fim is None or str(d_fim) == '' or str(d_fim) >= d_str):
                    return float(r['carga_seg_qui']), float(r['carga_sexta'])
            return 8.17, 6.25 

        ferias_set = set()
        for _, vf in df_ferias_rh.iterrows():
            mat_f = str(vf['matricula']).strip()
            try:
                start_f = pd.to_datetime(vf['data_inicio']).date()
                end_f = pd.to_datetime(vf['data_fim']).date()
                for i in range((end_f - start_f).days + 1):
                    ferias_set.add((mat_f, start_f + timedelta(days=i)))
            except: pass

        tabela_ponto = []
        dados_carga_rh = []

        for _, colab in df_colab_rh.iterrows():
            d_adm = pd.to_datetime(colab['data_admissao'], format='%Y-%m-%d', errors='coerce').date() if pd.notna(colab['data_admissao']) and str(colab['data_admissao']).strip() != '' else date.min
            d_dem = pd.to_datetime(colab['data_demissao'], format='%Y-%m-%d', errors='coerce').date() if pd.notna(colab['data_demissao']) and str(colab['data_demissao']).strip() != '' else date.max
            
            if d_adm > data_fim_rh or d_dem < data_ini_rh:
                continue

            mat = str(colab['matricula']).strip()
            vinculo = classificar_vinculo(mat)
            linha_ponto = {'Matrícula': mat, 'Vínculo': vinculo, 'Operador': colab['nome']}
            cap_mensal_operador = 0.0
            
            for d in dias_mes:
                d_str_br_curto = d.strftime("%d/%m")
                d_str_iso = d.strftime("%Y-%m-%d")
                d_str_br_full = d.strftime("%d/%m/%Y")
                
                if d < d_adm or d > d_dem:
                    linha_ponto[d_str_br_curto] = "-"
                    continue
                
                em_ferias = (mat, d) in ferias_set
                is_feriado = d_str_iso in feriados_bd or d.weekday() == 6
                
                if em_ferias or is_feriado:
                    meta = 0.0
                else:
                    c_sq, c_sx = get_carga_rapida(d) 
                    if d.weekday() <= 3: meta = c_sq
                    elif d.weekday() == 4: meta = c_sx
                    else: meta = 0.0
                    
                cap_mensal_operador += meta
                
                apontado = apont_dict.get((mat, d_str_br_full), 0.0)
                saldo = apontado - meta
                linha_ponto[d_str_br_curto] = round(saldo, 2)
                
            tabela_ponto.append(linha_ponto)
            dados_carga_rh.append({
                'matricula': mat,
                'operador': colab['nome'],
                'vinculo': vinculo,
                'linha': colab['linha'],
                'capacidade': cap_mensal_operador
            })
            
        df_ponto_final = pd.DataFrame(tabela_ponto)
        
        if not df_ponto_final.empty:
            # Índice numérico único garantido (corrige KeyError no Styler em Dezembro)
            df_ponto_final = df_ponto_final.reset_index(drop=True)
            colunas_dias = list(dict.fromkeys([
                d.strftime("%d/%m") for d in dias_mes if d.strftime("%d/%m") in df_ponto_final.columns
            ]))
            try:
                styled_df = df_ponto_final.style.map(color_ponto, subset=colunas_dias)
            except AttributeError:
                styled_df = df_ponto_final.style.applymap(color_ponto, subset=colunas_dias)
            st.dataframe(styled_df, width="stretch", hide_index=True)

        st.markdown("---")

        st.markdown("### 📊 Análise de Capacidade vs Apontamento")
        st.write("A barra verde ao fundo representa a disponibilidade do colaborador. As colunas coloridas representam o que foi apontado.")
        
        df_carga = pd.DataFrame(dados_carga_rh)
        
        if not df_carga.empty:
            if not df_ap_rh.empty:
                def calc_normais(r):
                    val = r['horas_normais'] if r['tipo'] in ['Produção Normal', 'Retrabalho'] else 0
                    if val == 0 and r['tipo'] in ['Produção Normal', 'Retrabalho'] and pd.notna(r['saldo_bh']) and r['saldo_bh'] > 0:
                        val = r['saldo_bh']
                    return val

                def calc_bh(r):
                    if r['tipo'] in ['Falta/Atraso', 'Atestado / Justificada'] and pd.notna(r['atividade']) and 'Banco de Horas' in str(r['atividade']):
                        if r['horas_normais'] > 0:
                            return r['horas_normais']
                        elif pd.notna(r['saldo_bh']) and r['saldo_bh'] < 0:
                            return abs(r['saldo_bh'])
                    return 0

                df_ap_rh['h_normais'] = df_ap_rh.apply(calc_normais, axis=1)
                df_ap_rh['paradas'] = df_ap_rh.apply(lambda r: r['horas_normais'] if r['tipo'] == 'Parada' else 0, axis=1)
                df_ap_rh['atestados'] = df_ap_rh.apply(lambda r: r['horas_normais'] if r['tipo'] in ['Atestado / Justificada', 'Falta/Atraso'] and ('Banco de Horas' not in str(r['atividade'])) else 0, axis=1)
                df_ap_rh['banco_horas'] = df_ap_rh.apply(calc_bh, axis=1)
                df_ap_rh['he50'] = df_ap_rh['he_50']
                df_ap_rh['he100'] = df_ap_rh['he_100']
                
                df_consumo_op = df_ap_rh.groupby('mat_clean')[['h_normais', 'paradas', 'atestados', 'banco_horas', 'he50', 'he100']].sum().reset_index().rename(columns={'mat_clean': 'matricula'})
            else:
                df_consumo_op = pd.DataFrame(columns=['matricula', 'h_normais', 'paradas', 'atestados', 'banco_horas', 'he50', 'he100'])
            
            df_consumo_op['total_apontado'] = df_consumo_op[['h_normais', 'paradas', 'atestados', 'banco_horas', 'he50', 'he100']].sum(axis=1) if not df_consumo_op.empty else 0
            
            df_plot_carga = pd.merge(df_carga, df_consumo_op, on='matricula', how='left').fillna(0)
            df_plot_carga['capacidade_liquida'] = (df_plot_carga['capacidade'] - df_plot_carga['banco_horas']).apply(lambda x: max(0, x))
            
            # --- SEPARAÇÃO DE HORAS DISPONÍVEIS: CONTRATADOS vs TERCEIROS ---
            df_cont = df_plot_carga[df_plot_carga['vinculo'] == 'Contratado']
            df_terc = df_plot_carga[df_plot_carga['vinculo'] == 'Terceiro']
            
            c_v1, c_v2, c_v3 = st.columns(3)
            c_v1.metric("Horas Disponíveis (Total)", f"{df_plot_carga['capacidade_liquida'].sum():.1f}h", f"{len(df_plot_carga)} colaboradores", delta_color="off")
            c_v2.metric("Horas Disponíveis (Contratados)", f"{df_cont['capacidade_liquida'].sum():.1f}h", f"{len(df_cont)} contratados", delta_color="off")
            c_v3.metric("Horas Disponíveis (Terceiros)", f"{df_terc['capacidade_liquida'].sum():.1f}h", f"{len(df_terc)} terceiros", delta_color="off")
            
            filtro_vinc = st.radio(
                "Visualizar no gráfico:",
                ["Todos", "Contratados", "Terceiros"],
                horizontal=True,
                key="radio_vinculo_rh"
            )
            if filtro_vinc == "Contratados":
                df_plot_carga = df_cont.copy()
            elif filtro_vinc == "Terceiros":
                df_plot_carga = df_terc.copy()
            # ----------------------------------------------------------------

            df_plot_carga = df_plot_carga.sort_values(by='total_apontado', ascending=False)
            
            if not df_plot_carga.empty:
                base_paradas = df_plot_carga['h_normais']
                base_atestados = base_paradas + df_plot_carga['paradas']
                base_he50 = base_atestados + df_plot_carga['atestados']
                base_he100 = base_he50 + df_plot_carga['he50']
                base_bh_capacidade = df_plot_carga['capacidade_liquida']
                
                tot_cap = df_plot_carga['capacidade_liquida'].sum()
                tot_hn = df_plot_carga['h_normais'].sum()
                tot_par = df_plot_carga['paradas'].sum()
                tot_ate = df_plot_carga['atestados'].sum()
                tot_bh = df_plot_carga['banco_horas'].sum()
                tot_he50 = df_plot_carga['he50'].sum()
                tot_he100 = df_plot_carga['he100'].sum()
                
                fig_carga = go.Figure()
                fig_carga.add_trace(go.Bar(x=df_plot_carga['operador'], y=df_plot_carga['capacidade_liquida'], name=f'Disp. Líquida ({tot_cap:.1f}h)', marker_color='#28a745', offsetgroup=0))
                fig_carga.add_trace(go.Bar(x=df_plot_carga['operador'], y=df_plot_carga['banco_horas'], name=f'Folga / BH ({tot_bh:.1f}h)', marker_color='#85e0a3', offsetgroup=0, base=base_bh_capacidade))
                fig_carga.add_trace(go.Bar(x=df_plot_carga['operador'], y=df_plot_carga['h_normais'], name=f'Normais/Trab. ({tot_hn:.1f}h)', marker_color='#004a99', offsetgroup=1, base=0))
                fig_carga.add_trace(go.Bar(x=df_plot_carga['operador'], y=df_plot_carga['paradas'], name=f'Paradas ({tot_par:.1f}h)', marker_color='#ffc107', offsetgroup=1, base=base_paradas))
                fig_carga.add_trace(go.Bar(x=df_plot_carga['operador'], y=df_plot_carga['atestados'], name=f'Atestados/Faltas ({tot_ate:.1f}h)', marker_color='#dc3545', offsetgroup=1, base=base_atestados))
                fig_carga.add_trace(go.Bar(x=df_plot_carga['operador'], y=df_plot_carga['he50'], name=f'HE 50% ({tot_he50:.1f}h)', marker_color='#fd7e14', offsetgroup=1, base=base_he50))
                fig_carga.add_trace(go.Bar(x=df_plot_carga['operador'], y=df_plot_carga['he100'], name=f'HE 100% ({tot_he100:.1f}h)', marker_color='#d9480f', offsetgroup=1, base=base_he100))
                
                fig_carga.update_layout(barmode='group', height=450, margin=dict(l=20, r=20, t=30, b=20),
                                        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="center", x=0.5))
                st.plotly_chart(fig_carga, width="stretch", key="bar_carga_rh")
            else:
                st.info(f"Nenhum colaborador encontrado no filtro '{filtro_vinc}'.")
        else:
            st.info("Sem dados para a visão de capacidade.")

        st.markdown("---")
        
        col_rh_bot1, col_rh_bot2 = st.columns(2)
        
        with col_rh_bot1:
            st.markdown("### 🤒 Absenteísmo da Fábrica")
            
            if not df_ap_rh.empty and 'dados_carga_rh' in locals() and dados_carga_rh:
                df_abs = pd.merge(df_ap_rh, df_colab_rh[['nome', 'linha']], left_on='operador', right_on='nome', how='left')
                df_carga_abs = pd.DataFrame(dados_carga_rh)
                
                linhas_disp = ["- Todas as Linhas -"] + df_abs['linha'].dropna().unique().tolist()
                linha_sel = st.selectbox("Filtro por Setor/Linha:", linhas_disp, key="sb_linha_rh_abs")
                
                if linha_sel != "- Todas as Linhas -":
                    df_abs = df_abs[df_abs['linha'] == linha_sel]
                    df_carga_abs = df_carga_abs[df_carga_abs['linha'] == linha_sel]
                
                # 1. NUMERADOR: Atestados + Declarações + Faltas + Atrasos (Exclui Banco de Horas)
                df_abs['is_ausencia'] = df_abs.apply(lambda r: r['tipo'] in ['Falta/Atraso', 'Atestado / Justificada'] and 'Banco de Horas' not in str(r['atividade']), axis=1)
                total_ausencia = df_abs[df_abs['is_ausencia']]['horas_normais'].sum()
                
                # 2. BANCO DE HORAS: Horas que o colaborador foi dispensado para ficar em casa
                df_abs['is_folga_bh'] = df_abs.apply(lambda r: 'Banco de Horas' in str(r['atividade']), axis=1)
                total_folga_bh = df_abs[df_abs['is_folga_bh']]['horas_normais'].sum()
                
                # 3. HORAS DISPONÍVEIS: Capacidade nominal de contrato vinda dos parâmetros de jornada do mês
                horas_disponiveis = df_carga_abs['capacidade'].sum()
                
                # 4. DENOMINADOR: Horas Disponíveis - Banco de Horas
                denominador = horas_disponiveis - total_folga_bh
                
                taxa_geral = (total_ausencia / denominador * 100) if denominador > 0 else 0.0
                
                if denominador > 0:
                    fig_pie = px.pie(names=['Disponibilidade Líquida', 'Ausências (Absenteísmo Real)'], 
                                    values=[max(0, denominador - total_ausencia), total_ausencia],
                                    title=f"Taxa de Absenteísmo Real: {taxa_geral:.1f}%",
                                    color_discrete_sequence=['#28a745', '#dc3545'])
                    fig_pie.update_layout(height=400, margin=dict(l=20, r=20, t=40, b=20))
                    st.plotly_chart(fig_pie, width="stretch", key="pie_abs_rh")
                else:
                    st.info("Sem horas disponíveis líquidas para calcular o absenteísmo neste filtro.")
            else:
                st.info("Sem dados de capacidade ou apontamentos suficientes para gerar o gráfico.")

        with col_rh_bot2:
            st.markdown("### 🔍 Raio-X Individual do Colaborador")
            if not df_ap_rh.empty:
                ops_lista = sorted(df_ap_rh['operador'].unique())
                op_sel = st.selectbox("Selecione o Colaborador:", ops_lista)
                
                df_op_ind = df_ap_rh[df_ap_rh['operador'] == op_sel]
                h_norm = df_op_ind.apply(lambda r: r['horas_normais'] if r['tipo'] in ['Produção Normal', 'Retrabalho'] else 0, axis=1).sum()
                h_par = df_op_ind.apply(lambda r: r['horas_normais'] if r['tipo'] == 'Parada' else 0, axis=1).sum()
                
                h_ates = df_op_ind.apply(lambda r: r['horas_normais'] if r['tipo'] in ['Atestado / Justificada', 'Falta/Atraso'] and r['atividade'] != 'Banco de Horas' else 0, axis=1).sum()
                h_bh = df_op_ind.apply(lambda r: r['horas_normais'] if r['tipo'] == 'Falta/Atraso' and r['atividade'] == 'Banco de Horas' else 0, axis=1).sum()
                
                h_he50 = df_op_ind['he_50'].sum()
                h_he100 = df_op_ind['he_100'].sum()
                
                if (h_norm + h_par + h_ates + h_bh + h_he50 + h_he100) > 0:
                    df_pie_ind = pd.DataFrame({
                        'Métrica': ['Horas Normais', 'Banco de Horas', 'Atestados/Faltas', 'Paradas', 'HE 50%', 'HE 100%'],
                        'Horas': [h_norm, h_bh, h_ates, h_par, h_he50, h_he100]
                    })
                    fig_ind = px.pie(
                        df_pie_ind,
                        names='Métrica',
                        values='Horas',
                        hole=0.4,
                        title=f"Composição de Horas: {op_sel}",
                        color='Métrica',
                        color_discrete_map={
                            'Horas Normais': '#004a99',     
                            'Banco de Horas': '#6cb2eb',    
                            'Atestados/Faltas': '#dc3545',  
                            'Paradas': '#ffc107',           
                            'HE 50%': '#fd7e14',            
                            'HE 100%': '#d9480f'            
                        }
                    )
                    fig_ind.update_layout(height=400, margin=dict(l=20, r=20, t=40, b=20),
                                          legend=dict(orientation="h", yanchor="bottom", y=-0.1, xanchor="center", x=0.5))
                    st.plotly_chart(fig_ind, width="stretch", key="pie_ind_rh")
                else:
                    st.info("Colaborador não tem apontamentos suficientes neste mês.")
            else:
                st.info("Sem dados para análise individual.")

# ------------------------------------------
# ABA: ORDENS DE PRODUÇÃO
# ------------------------------------------
elif menu_selecionado == "📋 Ordens de Produção":
    if user_role == "viewer":
        st.error("🔒 Acesso Restrito - Modo de Visualização Gerencial (Apenas Leitura)")
    else:
        st.markdown("## 📋 Gestão de Ordens de Produção")
        mapa_prio_label = {1: "1 - Urgente", 2: "2 - Normal", 3: "3 - Baixa"}
        mapa_prio_val = {"1 - Urgente": 1, "2 - Normal": 2, "3 - Baixa": 3}

        col_ord1, col_ord2 = st.columns(2)
        
        with col_ord1:
            with st.expander("➕ Cadastrar Nova SO/WO", expanded=True):
                linhas_disponiveis = pd.read_sql_query("SELECT DISTINCT linha FROM colaboradores WHERE linha IS NOT NULL AND linha != ''", engine)['linha'].tolist()
                if "Trabalho de Campo" not in linhas_disponiveis:
                    linhas_disponiveis.append("Trabalho de Campo")
                linhas_disponiveis.sort()
                
                df_categorias = pd.read_sql_query("SELECT categoria FROM categorias_produto ORDER BY categoria", engine)
                cats_disponiveis = df_categorias['categoria'].tolist() if not df_categorias.empty else []
                
                with st.form("form_nova_wo", clear_on_submit=True):
                    so_n = st.text_input("Sales Order (SO)*")
                    wo_n = st.text_input("Work Order (WO) - Deixe em branco para Reserva de Slot")
                    item_n = st.text_input("Item (Opcional)") 
                    
                    c_lin, c_cat = st.columns(2)
                    linha_n = c_lin.selectbox("Linha de Produção Predominante*", ["- Selecione -"] + linhas_disponiveis)
                    cat_n = c_cat.selectbox("Categoria de Produto*", ["- Selecione -"] + cats_disponiveis)
                    
                    cli_n = st.text_input("Cliente*")
                    prod_n = st.text_input("Nome do Produto / Descrição da Reserva*")
                    
                    c_qtd, c_hr = st.columns(2)
                    qtd_n = c_qtd.number_input("Quantidade*", min_value=1, step=1)
                    hr_ven = c_hr.number_input("Horas Vendidas / Estimadas*", min_value=0.0, step=0.5, value=0.0)
                    
                    st.markdown("**⚙️ Parâmetros de Planejamento Automático**")
                    c_p1, c_p2 = st.columns(2)
                    dt_ini_prev_n = c_p1.date_input("Início Previsto (Liberação):", value=date.today(), format="DD/MM/YYYY")
                    ordem_exec_n = c_p2.number_input(
                        "Etapa / Ordem na SO:",
                        min_value=1, max_value=10, value=1, step=1,
                        help="Mesmo número = iniciam juntas (paralelas). Número maior = aguarda a etapa anterior terminar."
                    )
                    
                    c_p3, c_p4 = st.columns(2)
                    prio_n = c_p3.selectbox("Prioridade:", ["1 - Urgente", "2 - Normal", "3 - Baixa"], index=1)
                    max_ops_n = c_p4.number_input(
                        "Máx. Operadores Simultâneos:",
                        min_value=1, max_value=10, value=1, step=1,
                        help="Limite físico de pessoas trabalhando juntas nesta WO."
                    )
                    
                    if st.form_submit_button("💾 Criar Ordem / Reserva", type="primary", width="content"):
                        if not so_n or not cli_n or not prod_n or linha_n == "- Selecione -" or cat_n == "- Selecione -" or hr_ven <= 0:
                            st.error("❌ Preencha os campos obrigatórios (*). As Horas Vendidas/Estimadas devem ser maiores que zero.")
                        else:
                            is_reserva = not wo_n.strip()
                            wo_final = f"RES-{int(time_sys.time() % 100000)}" if is_reserva else wo_n.strip()
                            item_final = "-" if not item_n.strip() else item_n.strip()
                            status_inicial = "Reserva Estratégica" if is_reserva else "Não iniciada"
                            
                            cursor.execute("""
                                INSERT INTO projetos (
                                    so, wo, linha, categoria_produto, customer, item, product_name,
                                    qtde, status_producao, horas_vendidas,
                                    data_inicio_prevista, ordem_execucao, prioridade, max_ops
                                ) 
                                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                            """, (
                                so_n.strip(), wo_final, linha_n, cat_n, cli_n.strip(), item_final, prod_n.strip(),
                                qtd_n, status_inicial, hr_ven,
                                dt_ini_prev_n.strftime("%Y-%m-%d"), int(ordem_exec_n), mapa_prio_val[prio_n], int(max_ops_n)
                            ))
                            conn.commit()
                            st.success(f"✔️ {'Reserva de Slot' if is_reserva else 'Ordem de Produção'} registrada com sucesso!")
                            st.rerun()

        with col_ord2:
            with st.expander("✏️ Gerenciar / Atualizar Ordem", expanded=True):
                df_status_edit = pd.read_sql_query("""
                    SELECT so, wo, customer, item, product_name, qtde, horas_vendidas, status_producao,
                           categoria_produto, data_inicio_prevista, ordem_execucao, prioridade, max_ops
                    FROM projetos
                    WHERE UPPER(TRIM(status_producao)) != 'FINALIZADO' OR status_producao IS NULL
                """, engine)
                
                if not df_status_edit.empty:
                    df_sos_ativas = df_status_edit[['so', 'customer']].drop_duplicates()
                    lista_sos_edit = ["- Selecione -"] + sorted([f"{r['so']} - {r['customer'] if pd.notna(r['customer']) else 'Desconhecido'}" for _, r in df_sos_ativas.iterrows()])
                    so_edit_sel = st.selectbox("1. Selecione o Projeto (SO):", lista_sos_edit, key="so_edit_status")
                    
                    if so_edit_sel != "- Selecione -":
                        so_clean = str(so_edit_sel.split(" - ")[0]).strip()
                        df_wos_ativas = df_status_edit[df_status_edit['so'].astype(str).str.strip() == so_clean]
                        
                        lista_wos_edit = ["- Selecione -"] + [f"{r['wo']} - {r['product_name'] if pd.notna(r['product_name']) else 'Desconhecido'}" for _, r in df_wos_ativas.iterrows()]
                        wo_edit_sel = st.selectbox("2. Selecione a Ordem (WO):", lista_wos_edit, key="wo_edit_status")
                        
                        if wo_edit_sel != "- Selecione -":
                            wo_clean_edit = str(wo_edit_sel.split(" - ")[0]).strip()
                            filtro_wo = df_wos_ativas[df_wos_ativas['wo'].astype(str).str.strip() == wo_clean_edit]
                            
                            if not filtro_wo.empty:
                                row_wo = filtro_wo.iloc[0]
                                
                                st.markdown("---")
                                st.write("**Atualizar Dados da Ordem**")
                                novo_wo = st.text_input("Work Order (WO)", value=row_wo['wo'])
                                novo_item = st.text_input("Item", value=row_wo['item'])
                                novo_nome = st.text_input("Produto", value=row_wo['product_name'])
                                
                                df_categorias_ed = pd.read_sql_query("SELECT categoria FROM categorias_produto ORDER BY categoria", engine)
                                cats_disponiveis_ed = df_categorias_ed['categoria'].tolist() if not df_categorias_ed.empty else ["- Vazio -"]
                                cat_atual = row_wo['categoria_produto'] if 'categoria_produto' in row_wo and pd.notna(row_wo['categoria_produto']) else "- Vazio -"
                                idx_cat = cats_disponiveis_ed.index(cat_atual) if cat_atual in cats_disponiveis_ed else 0
                                nova_cat = st.selectbox("Categoria de Produto", cats_disponiveis_ed, index=idx_cat)
                                
                                c_ed1, c_ed2, c_ed3 = st.columns(3)
                                nova_qtd = c_ed1.number_input("Quantidade", value=int(row_wo['qtde']) if pd.notna(row_wo['qtde']) else 1, min_value=1, step=1)
                                novas_hr = c_ed2.number_input("Horas Vendidas", value=float(row_wo['horas_vendidas']) if pd.notna(row_wo['horas_vendidas']) else 0.0, min_value=0.0, step=0.5)
                                lista_st = ["Não iniciada", "Em Montagem", "Finalizado", "Parado (Material)", "Reserva Estratégica"]
                                novo_st = c_ed3.selectbox("Status", lista_st, index=lista_st.index(row_wo['status_producao']) if row_wo['status_producao'] in lista_st else 0)
                                
                                # --- Campos de Planejamento Automático na Edição ---
                                dt_prev_atual = pd.to_datetime(row_wo['data_inicio_prevista'], errors='coerce')
                                dt_prev_val = dt_prev_atual.date() if pd.notna(dt_prev_atual) else date.today()
                                ordem_val = int(row_wo['ordem_execucao']) if pd.notna(row_wo['ordem_execucao']) else 1
                                prio_val = int(row_wo['prioridade']) if pd.notna(row_wo['prioridade']) else 2
                                max_ops_val = int(row_wo['max_ops']) if pd.notna(row_wo['max_ops']) else 1
                                
                                c_edp1, c_edp2 = st.columns(2)
                                nova_dt_prev = c_edp1.date_input("Início Previsto:", value=dt_prev_val, format="DD/MM/YYYY", key="ed_dt_prev_wo")
                                nova_ordem = c_edp2.number_input("Etapa / Ordem na SO:", min_value=1, max_value=10, value=ordem_val, step=1, key="ed_ordem_wo")
                                
                                c_edp3, c_edp4 = st.columns(2)
                                opcoes_prio = ["1 - Urgente", "2 - Normal", "3 - Baixa"]
                                nova_prio = c_edp3.selectbox("Prioridade:", opcoes_prio, index=opcoes_prio.index(mapa_prio_label.get(prio_val, "2 - Normal")), key="ed_prio_wo")
                                novo_max_ops = c_edp4.number_input("Máx. Operadores Simultâneos:", min_value=1, max_value=10, value=max_ops_val, step=1, key="ed_max_ops_wo")
                                
                                c_btn1, c_btn2 = st.columns([3, 1])
                                
                                if c_btn1.button("💾 Atualizar Dados", type="primary", width="content"):
                                    if not novo_wo.strip() or not novo_nome.strip():
                                        st.error("A WO e o Produto não podem ficar em branco.")
                                    else:
                                        cursor.execute("""
                                            UPDATE projetos
                                            SET wo=%s, item=%s, product_name=%s, categoria_produto=%s, qtde=%s,
                                                horas_vendidas=%s, status_producao=%s,
                                                data_inicio_prevista=%s, ordem_execucao=%s, prioridade=%s, max_ops=%s
                                            WHERE so=%s AND wo=%s
                                        """, (
                                            novo_wo.strip(), novo_item.strip(), novo_nome.strip(), nova_cat, nova_qtd,
                                            novas_hr, novo_st,
                                            nova_dt_prev.strftime("%Y-%m-%d"), int(nova_ordem), mapa_prio_val[nova_prio], int(novo_max_ops),
                                            so_clean, wo_clean_edit
                                        ))
                                        
                                        if novo_wo.strip() != wo_clean_edit:
                                            cursor.execute("UPDATE planejamento SET wo=%s WHERE so=%s AND wo=%s", (novo_wo.strip(), so_clean, wo_clean_edit))
                                            cursor.execute("UPDATE apontamentos SET wo=%s, product_name=%s WHERE so=%s AND wo=%s", (novo_wo.strip(), novo_nome.strip(), so_clean, wo_clean_edit))
                                            
                                        conn.commit()
                                        st.success("✔️ Ordem e vínculos atualizados com sucesso!")
                                        time_sys.sleep(1.5)
                                        st.rerun()
                                        
                                if c_btn2.button("🗑️ Excluir Ordem", width="content"):
                                    cursor.execute("DELETE FROM projetos WHERE so=%s AND wo=%s", (so_clean, wo_clean_edit))
                                    cursor.execute("DELETE FROM planejamento WHERE so=%s AND wo=%s", (so_clean, wo_clean_edit))
                                    conn.commit()
                                    st.success("Ordem excluída da base de dados!")
                                    time_sys.sleep(1.5)
                                    st.rerun()
                            else:
                                st.error("❌ Ordem não encontrada para edição. O formato do dado pode estar incompatível no banco.")
                else:
                    st.info("Nenhuma ordem ativa encontrada.")

        st.markdown("### 📊 Ordens Registradas")
        df_ord_view = pd.read_sql_query("""
            SELECT so as "SO", wo as "WO", linha as "Linha", categoria_produto as "Categoria",
                   customer as "Cliente", product_name as "Produto", qtde as "Qtd",
                   horas_vendidas as "Horas", data_inicio_prevista as "Início Previsto",
                   COALESCE(ordem_execucao, 1) as "Etapa",
                   COALESCE(prioridade, 2) as "Prioridade",
                   COALESCE(max_ops, 1) as "Máx Ops",
                   status_producao as "Status"
            FROM projetos
            ORDER BY so, COALESCE(ordem_execucao, 1), wo
        """, engine)
        df_ord_view = padronizar_datas_para_tela(df_ord_view, ['Início Previsto'])
        df_ord_view['Prioridade'] = df_ord_view['Prioridade'].map(mapa_prio_label).fillna("2 - Normal")
        st.dataframe(df_ord_view, width="stretch", height=400, hide_index=True)

# ------------------------------------------
# ABA: PLANEJAMENTO E ALOCAÇÃO 
# ------------------------------------------
elif menu_selecionado == "📅 Planejamento de Carga":
    st.markdown("## 📅 Planejamento de Carga de Máquina e Operador")
    
    if user_role != "viewer":
        tab_aps_auto, tab_aps_realocar, tab_aps_sim = st.tabs([
            "🤖 Alocação Automática (APS)",
            "✏️ Realocar & Limpar",
            "🧪 Simulador de Cenários (What-If)"
        ])

        with tab_aps_auto:
            st.write("Selecione os projetos (SOs) pendentes para o sistema alocar automaticamente os operadores respeitando etapas, prioridades e capacidade finita.")

            df_wos_pend_auto = pd.read_sql_query("""
                SELECT so, wo, linha, customer, product_name, qtde, horas_vendidas,
                       data_inicio_prevista, COALESCE(ordem_execucao, 1) as ordem_execucao,
                       COALESCE(prioridade, 2) as prioridade, COALESCE(max_ops, 1) as max_ops
                FROM projetos
                WHERE (UPPER(TRIM(status_producao)) != 'FINALIZADO' OR status_producao IS NULL)
            """, engine)
            df_plan_atual_db = pd.read_sql_query("SELECT data_planejada, matricula, so, wo, unidade, horas_planejadas FROM planejamento", engine)
            wos_ja_plan_set = set(df_plan_atual_db['wo'].astype(str).str.strip().tolist()) if not df_plan_atual_db.empty else set()

            df_wos_pend_auto = df_wos_pend_auto[~df_wos_pend_auto['wo'].astype(str).str.strip().isin(wos_ja_plan_set)].copy()

            if df_wos_pend_auto.empty:
                st.info("🎉 Todas as Ordens de Produção ativas já estão alocadas no cronograma!")
            else:
                df_colabs_ativos_auto = pd.read_sql_query(
                    "SELECT matricula, nome, linha, data_admissao FROM colaboradores WHERE data_demissao IS NULL OR data_demissao = '' ORDER BY nome",
                    engine
                )
                sos_pend_df = df_wos_pend_auto[['so', 'customer']].drop_duplicates()
                opcoes_sos_auto = sorted([
                    f"{r['so']} - {r['customer'] if pd.notna(r['customer']) else 'Sem Cliente'}"
                    for _, r in sos_pend_df.iterrows()
                ])

                c_a1, c_a2, c_a3 = st.columns([2, 1, 1])
                sos_sel_auto = c_a1.multiselect(
                    "Projetos (SOs) para Alocar Automaticamente:",
                    options=opcoes_sos_auto,
                    default=opcoes_sos_auto,
                    key="ms_sos_aps_auto"
                )
                fator_seg_auto = c_a2.slider("Margem de Segurança (%):", 0, 50, 10, 5, key="sl_fator_aps_auto")
                horizonte_auto = c_a3.number_input("Horizonte Máx. (dias):", min_value=30, max_value=365, value=180, step=30, key="ni_horiz_aps_auto")

                regras_etapas_so = {}
                if sos_sel_auto:
                    st.markdown("#### ⚙️ Datas de Início, Equipe e Hierarquia por Projeto (SO)")
                    for so_label in sos_sel_auto:
                        so_cod = so_label.split(" - ")[0].strip()
                        with st.expander(f"📅 Configurar Etapas — {so_label}", expanded=False):
                            regras_etapas_so[so_cod] = render_config_etapas_so(so_cod, df_colabs_ativos_auto)

                if st.button("🚀 Gerar Prévia de Alocação Automática", type="primary", use_container_width=True, key="btn_rodar_aps_auto"):
                    if not sos_sel_auto:
                        st.warning("Selecione ao menos um projeto (SO).")
                    else:
                        with st.spinner("Calculando alocação por capacidade finita..."):
                            sos_clean_list = [s.split(" - ")[0].strip() for s in sos_sel_auto]
                            df_alvo_run = df_wos_pend_auto[df_wos_pend_auto['so'].isin(sos_clean_list)].copy()

                            cursor.execute("SELECT data FROM feriados")
                            feriados_run = {str(r[0]).strip() for r in cursor.fetchall()}

                            df_ferias_run = pd.read_sql_query("SELECT matricula, data_inicio, data_fim FROM ferias_colaboradores", engine)
                            ferias_run = set()
                            for _, vf in df_ferias_run.iterrows():
                                m_f = str(vf['matricula']).strip()
                                try:
                                    d1 = pd.to_datetime(vf['data_inicio']).date()
                                    d2 = pd.to_datetime(vf['data_fim']).date()
                                    for k_d in range((d2 - d1).days + 1):
                                        ferias_run.add((m_f, d1 + timedelta(days=k_d)))
                                except:
                                    pass

                            df_aus_run = pd.read_sql_query(
                                "SELECT matricula, data_registro, SUM(horas_normais) as h_aus FROM apontamentos WHERE tipo IN ('Atestado / Justificada', 'Falta/Atraso') GROUP BY matricula, data_registro",
                                engine
                            )
                            aus_run = {}
                            for _, ra in df_aus_run.iterrows():
                                try:
                                    dt_a = pd.to_datetime(ra['data_registro'], format="%d/%m/%Y").strftime("%Y-%m-%d")
                                    aus_run[(str(ra['matricula']).strip(), dt_a)] = float(ra['h_aus'] or 0.0)
                                except:
                                    pass

                            df_params_run = pd.read_sql_query(
                                "SELECT data_inicio, data_fim, carga_seg_qui, carga_sexta FROM parametros_jornada ORDER BY data_inicio DESC",
                                engine
                            )

                            df_previa, alertas_aps = executar_motor_alocacao_automatica(
                                df_wos_alvo=df_alvo_run,
                                df_colabs=df_colabs_ativos_auto,
                                df_plan_existente=df_plan_atual_db,
                                feriados_set=feriados_run,
                                ferias_set=ferias_run,
                                ausencias_dict=aus_run,
                                df_params_jornada=df_params_run,
                                fator_seguranca_pct=fator_seg_auto,
                                horizonte_dias=int(horizonte_auto),
                                regras_etapas_so=regras_etapas_so
                            )

                            st.session_state['aps_previa_df'] = df_previa
                            st.session_state['aps_previa_alertas'] = alertas_aps

            # Exibição da prévia em memória (antes de gravar no banco)
            if 'aps_previa_df' in st.session_state:
                df_prev = st.session_state['aps_previa_df']
                alertas_prev = st.session_state.get('aps_previa_alertas', [])

                for al in alertas_prev:
                    st.warning(al)

                if not df_prev.empty:
                    st.success(f"✔️ Prévia gerada em memória: **{len(df_prev['wo'].unique())} WOs** alocadas ({df_prev['horas_planejadas'].sum():.1f}h totais).")

                    df_resumo_prev = df_prev.groupby(['so', 'wo', 'linha', 'ordem_execucao', 'operador'], as_index=False).agg(
                        Inicio=('data_planejada', 'min'),
                        Fim=('data_planejada', 'max'),
                        Horas=('horas_planejadas', 'sum')
                    ).sort_values(by=['so', 'ordem_execucao', 'Inicio'])

                    df_resumo_view = padronizar_datas_para_tela(df_resumo_prev.copy(), ['Inicio', 'Fim']).rename(columns={
                        'so': 'SO', 'wo': 'WO', 'linha': 'Linha', 'ordem_execucao': 'Etapa',
                        'operador': 'Operador', 'Horas': 'Horas Alocadas'
                    })
                    st.dataframe(df_resumo_view, width="stretch", hide_index=True)

                    df_g_prev = df_resumo_prev.copy()
                    df_g_prev['start_dt'] = pd.to_datetime(df_g_prev['Inicio'])
                    df_g_prev['end_dt'] = pd.to_datetime(df_g_prev['Fim']) + pd.Timedelta(hours=23, minutes=59)
                    df_g_prev['Raia'] = "[" + df_g_prev['linha'] + "] " + df_g_prev['operador'].apply(lambda x: str(x).split()[0])

                    fig_prev = px.timeline(
                        df_g_prev, x_start="start_dt", x_end="end_dt", y="Raia", color="so",
                        hover_data=['wo', 'ordem_execucao', 'Horas'],
                        title="Prévia do Cronograma Automático (Ainda não gravado no banco)"
                    )
                    fig_prev.update_yaxes(autorange="reversed", title="")
                    fig_prev.update_layout(height=max(320, len(df_g_prev['Raia'].unique()) * 36), margin=dict(t=40, b=20))
                    st.plotly_chart(fig_prev, use_container_width=True, key="gantt_previa_aps")

                    cb_aps1, cb_aps2, cb_aps3 = st.columns(3)

                    output_aps = io.BytesIO()
                    with pd.ExcelWriter(output_aps, engine='openpyxl') as writer:
                        df_resumo_view.to_excel(writer, index=False, sheet_name='Resumo_Alocacao')
                        df_det_aps = padronizar_datas_para_tela(df_prev.copy(), ['data_planejada']).rename(columns={
                            'data_planejada': 'Data', 'matricula': 'Matrícula', 'operador': 'Operador',
                            'linha': 'Linha', 'so': 'SO', 'customer': 'Cliente', 'wo': 'WO',
                            'product_name': 'Produto', 'ordem_execucao': 'Etapa', 'horas_planejadas': 'Horas'
                        })
                        df_det_aps[['Data', 'Linha', 'Matrícula', 'Operador', 'SO', 'Cliente', 'WO', 'Produto', 'Etapa', 'Horas']].to_excel(
                            writer, index=False, sheet_name='Detalhado_Diario'
                        )
                        for s_name in writer.sheets:
                            ws = writer.sheets[s_name]
                            for col in ws.columns:
                                max_len = max(len(str(c.value or "")) for c in col)
                                ws.column_dimensions[col[0].column_letter].width = min(max_len + 4, 45)

                    cb_aps1.download_button(
                        label="📥 Baixar Prévia em Excel (.xlsx)",
                        data=output_aps.getvalue(),
                        file_name=f"Planejamento_Automatico_{date.today().strftime('%Y%m%d')}.xlsx",
                        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        use_container_width=True,
                        key="dl_previa_aps_xlsx"
                    )

                    if cb_aps2.button("💾 Efetivar Plano no Banco", type="primary", use_container_width=True, key="btn_salvar_aps_db"):
                        for _, r_aloc in df_prev.iterrows():
                            cursor.execute(
                                "INSERT INTO planejamento (data_planejada, matricula, so, wo, unidade, horas_planejadas) VALUES (%s,%s,%s,%s,%s,%s)",
                                (r_aloc['data_planejada'], r_aloc['matricula'], r_aloc['so'], r_aloc['wo'], r_aloc['unidade'], float(r_aloc['horas_planejadas'])),
                                prepare=False
                            )
                        conn.commit()
                        st.session_state.pop('aps_previa_df', None)
                        st.session_state.pop('aps_previa_alertas', None)
                        st.success("✔️ Plano automático gravado com sucesso no banco de dados!")
                        time_sys.sleep(1.5)
                        st.rerun()

                    if cb_aps3.button("🗑️ Descartar Prévia", use_container_width=True, key="btn_descartar_aps"):
                        st.session_state.pop('aps_previa_df', None)
                        st.session_state.pop('aps_previa_alertas', None)
                        st.rerun()

        with tab_aps_realocar:
            col_plan1, col_plan2 = st.columns(2)

            wos_com_plano = pd.read_sql_query("""
                SELECT DISTINCT pl.so, pl.wo, pl.unidade, p.product_name, p.customer, p.linha, p.horas_vendidas
                FROM planejamento pl
                LEFT JOIN projetos p ON pl.wo = p.wo
                WHERE UPPER(TRIM(p.status_producao)) != 'FINALIZADO' OR p.status_producao IS NULL
            """, engine)

            # COLUNA ESQUERDA: REALOCAR ORDEM JÁ PLANEJADA
            with col_plan1:
                with st.container(border=True):
                    st.markdown("### ✏️ Realocar Ordem Já Planejada")
                    st.caption("Troque o operador/equipe ou a data de início de uma WO já gravada no cronograma.")

                    if wos_com_plano.empty:
                        st.info("Nenhuma ordem ativa com planejamento para realocar.")
                    else:
                        df_so_real = wos_com_plano[['so', 'customer']].drop_duplicates()
                        lista_so_real = ["- Selecione -"] + sorted([
                            f"{r['so']} - {r['customer'] if pd.notna(r['customer']) else 'Desconhecido'}"
                            for _, r in df_so_real.iterrows()
                        ])
                        so_real_sel = st.selectbox("1. Selecione o Projeto (SO):", lista_so_real, key="sb_so_realocar")

                        if so_real_sel != "- Selecione -":
                            so_real_clean = so_real_sel.split(" - ")[0].strip()
                            df_wos_real = wos_com_plano[wos_com_plano['so'] == so_real_clean]
                            lista_wos_real = ["- Selecione -"] + [
                                f"{r['wo']} - {r['product_name'] if pd.notna(r['product_name']) else 'Desconhecido'} | Unidade: {r['unidade']}"
                                for _, r in df_wos_real.iterrows()
                            ]
                            wo_real_sel = st.selectbox("2. Selecione a WO para realocar:", lista_wos_real, key="sb_wo_realocar")

                            if wo_real_sel != "- Selecione -":
                                p_esq, p_dir = wo_real_sel.split(" | Unidade: ")
                                wo_real_clean = p_esq.split(" - ")[0].strip()
                                und_real_clean = p_dir.strip()

                                row_info_real = df_wos_real[
                                    (df_wos_real['wo'].astype(str).str.strip() == wo_real_clean) &
                                    (df_wos_real['unidade'].astype(str).str.strip() == und_real_clean)
                                ].iloc[0]

                                linha_real = str(row_info_real['linha'] or "").strip()
                                etapa_real = _normalizar_etapa(linha_real)

                                # Consulta alocação atual e horas já apontadas
                                df_aloc_atual = pd.read_sql_query("""
                                    SELECT p.matricula, c.nome, MIN(p.data_planejada) as dt_ini, MAX(p.data_planejada) as dt_fim, SUM(p.horas_planejadas) as h_plan
                                    FROM planejamento p
                                    LEFT JOIN colaboradores c ON p.matricula = c.matricula
                                    WHERE p.wo = %(wo)s AND p.unidade = %(und)s
                                    GROUP BY p.matricula, c.nome
                                """, engine, params={"wo": wo_real_clean, "und": und_real_clean})

                                total_h_plan_atual = float(df_aloc_atual['h_plan'].sum()) if not df_aloc_atual.empty else float(row_info_real['horas_vendidas'] or 0.0)

                                cursor.execute(
                                    "SELECT COALESCE(SUM(horas_normais + he_50 + he_100), 0) FROM apontamentos WHERE wo = %s AND tipo = 'Produção Normal'",
                                    (wo_real_clean,)
                                )
                                h_ja_apontadas = float(cursor.fetchone()[0] or 0.0)
                                saldo_restante_h = max(0.0, round(total_h_plan_atual - h_ja_apontadas, 2))

                                ops_atuais_str = ", ".join(df_aloc_atual['nome'].dropna().tolist()) if not df_aloc_atual.empty else "N/A"
                                st.info(
                                    f"🏭 **Linha:** {linha_real} | 👥 **Atual:** {ops_atuais_str}\n\n"
                                    f"⏱️ **Planejado:** {total_h_plan_atual:.1f}h | **Já Apontado:** {h_ja_apontadas:.1f}h | **Saldo Restante:** {saldo_restante_h:.1f}h"
                                )

                                # Seletor de novo(s) operador(es)
                                df_colabs_real = pd.read_sql_query(
                                    "SELECT matricula, nome, linha, data_admissao FROM colaboradores WHERE data_demissao IS NULL OR data_demissao = '' ORDER BY nome",
                                    engine
                                )
                                df_ops_linha_r = df_colabs_real[df_colabs_real['linha'].fillna("").str.strip() == linha_real]
                                if df_ops_linha_r.empty:
                                    df_ops_linha_r = df_colabs_real
                                opcoes_ops_r = [f"{r['matricula']} - {r['nome']}" for _, r in df_ops_linha_r.iterrows()]

                                if etapa_real == "Elétrica":
                                    op_novo_el = st.selectbox("3. Novo Operador (Elétrica — Individual):", opcoes_ops_r, key="sb_op_real_el")
                                    mats_novos = [op_novo_el.split(" - ")[0].strip()] if op_novo_el else []
                                    iniciar_junto_r = False
                                else:
                                    ops_novos_grp = st.multiselect("3. Novo(s) Operador(es) (Grupo):", opcoes_ops_r, key="ms_op_real_grp")
                                    mats_novos = [o.split(" - ")[0].strip() for o in ops_novos_grp]
                                    iniciar_junto_r = st.checkbox("Iniciar grupo junto", value=True, key="chk_junto_real")

                                c_r1, c_r2 = st.columns(2)
                                nova_dt_real = c_r1.date_input("4. Nova Data de Início:", value=date.today(), format="DD/MM/YYYY", key="dt_nova_real")
                                modo_horas_r = c_r2.radio(
                                    "Horas a Realocar:",
                                    ["Saldo Restante", "Carga Total Planejada"],
                                    index=0 if saldo_restante_h > 0 else 1,
                                    key="rad_horas_real"
                                )
                                horas_a_realocar = saldo_restante_h if modo_horas_r == "Saldo Restante" else total_h_plan_atual

                                if st.button("🔄 Confirmar Realocação", type="primary", use_container_width=True, key="btn_exec_realocar"):
                                    if not mats_novos:
                                        st.error("❌ Selecione pelo menos um operador.")
                                    elif horas_a_realocar <= 0.05:
                                        st.error("❌ Não há saldo de horas pendente para realocar. Escolha 'Carga Total Planejada' se desejar replanejar do zero.")
                                    else:
                                        # Carrega plano existente EXCLUINDO a WO que está sendo realocada
                                        df_plan_sem_wo = pd.read_sql_query(
                                            "SELECT data_planejada, matricula, so, wo, unidade, horas_planejadas FROM planejamento WHERE NOT (wo = %(wo)s AND unidade = %(und)s)",
                                            engine,
                                            params={"wo": wo_real_clean, "und": und_real_clean}
                                        )
                                        cursor.execute("SELECT data FROM feriados")
                                        feriados_r = {str(r[0]).strip() for r in cursor.fetchall()}

                                        df_ferias_r = pd.read_sql_query("SELECT matricula, data_inicio, data_fim FROM ferias_colaboradores", engine)
                                        ferias_r = set()
                                        for _, vf in df_ferias_r.iterrows():
                                            m_f = str(vf['matricula']).strip()
                                            try:
                                                d1 = pd.to_datetime(vf['data_inicio']).date()
                                                d2 = pd.to_datetime(vf['data_fim']).date()
                                                for k_d in range((d2 - d1).days + 1):
                                                    ferias_r.add((m_f, d1 + timedelta(days=k_d)))
                                            except:
                                                pass

                                        df_aus_r = pd.read_sql_query(
                                            "SELECT matricula, data_registro, SUM(horas_normais) as h_aus FROM apontamentos WHERE tipo IN ('Atestado / Justificada', 'Falta/Atraso') GROUP BY matricula, data_registro",
                                            engine
                                        )
                                        aus_r = {}
                                        for _, ra in df_aus_r.iterrows():
                                            try:
                                                dt_a = pd.to_datetime(ra['data_registro'], format="%d/%m/%Y").strftime("%Y-%m-%d")
                                                aus_r[(str(ra['matricula']).strip(), dt_a)] = float(ra['h_aus'] or 0.0)
                                            except:
                                                pass

                                        df_params_r = pd.read_sql_query(
                                            "SELECT data_inicio, data_fim, carga_seg_qui, carga_sexta FROM parametros_jornada ORDER BY data_inicio DESC",
                                            engine
                                        )

                                        df_wo_unica = pd.DataFrame([{
                                            'so': so_real_clean,
                                            'wo': wo_real_clean,
                                            'linha': linha_real,
                                            'customer': row_info_real['customer'],
                                            'product_name': row_info_real['product_name'],
                                            'unidade': und_real_clean,
                                            'horas_vendidas': horas_a_realocar,
                                            'data_inicio_prevista': nova_dt_real.strftime("%Y-%m-%d"),
                                            'ordem_execucao': 1,
                                            'prioridade': 1,
                                            'max_ops': len(mats_novos)
                                        }])

                                        regras_real = {
                                            so_real_clean: {
                                                etapa_real: {
                                                    "ordem": 1,
                                                    "data_inicio": nova_dt_real,
                                                    "modo": "Início Direto",
                                                    "percentual": 0,
                                                    "operadores_especificos": mats_novos,
                                                    "qtd_grupo": len(mats_novos),
                                                    "iniciar_junto": iniciar_junto_r
                                                }
                                            }
                                        }

                                        df_nova_aloc, alertas_r = executar_motor_alocacao_automatica(
                                            df_wos_alvo=df_wo_unica,
                                            df_colabs=df_colabs_real,
                                            df_plan_existente=df_plan_sem_wo,
                                            feriados_set=feriados_r,
                                            ferias_set=ferias_r,
                                            ausencias_dict=aus_r,
                                            df_params_jornada=df_params_r,
                                            fator_seguranca_pct=0,
                                            horizonte_dias=180,
                                            regras_etapas_so=regras_real
                                        )

                                        if not df_nova_aloc.empty:
                                            cursor.execute("DELETE FROM planejamento WHERE wo = %s AND unidade = %s", (wo_real_clean, und_real_clean))
                                            for _, r_al in df_nova_aloc.iterrows():
                                                cursor.execute(
                                                    "INSERT INTO planejamento (data_planejada, matricula, so, wo, unidade, horas_planejadas) VALUES (%s,%s,%s,%s,%s,%s)",
                                                    (r_al['data_planejada'], r_al['matricula'], r_al['so'], r_al['wo'], r_al['unidade'], float(r_al['horas_planejadas'])),
                                                    prepare=False
                                                )
                                            conn.commit()
                                            st.success(f"✔️ WO {wo_real_clean} realocada com sucesso ({horas_a_realocar:.1f}h)!")
                                            for a_r in alertas_r:
                                                st.warning(a_r)
                                            time_sys.sleep(1.5)
                                            st.rerun()
                                        else:
                                            st.error("❌ Não foi possível realocar com os parâmetros selecionados.")
                                            for a_r in alertas_r:
                                                st.warning(a_r)

            # COLUNA DIREITA: LIMPEZA DE PLANEJAMENTO
            with col_plan2:
                with st.expander("🗑️ Limpar Alocação do Cronograma", expanded=True):
                    if not wos_com_plano.empty:
                        df_so_cust_rep = wos_com_plano[['so', 'customer']].drop_duplicates()
                        lista_sos_replan = ["- Selecione -"] + sorted([
                            f"{r['so']} - {r['customer'] if pd.notna(r['customer']) else 'Desconhecido'}"
                            for _, r in df_so_cust_rep.iterrows()
                        ])
                        so_replan_full = st.selectbox("1. Selecione o Projeto (SO):", lista_sos_replan, key="so_replan_del")

                        if so_replan_full != "- Selecione -":
                            so_replan = so_replan_full.split(" - ")[0].strip()

                            st.write("")
                            if st.button(f"🚨 Excluir TODO o Planejamento do Projeto ({so_replan})", type="primary", use_container_width=True):
                                cursor.execute("DELETE FROM planejamento WHERE so = %s", (so_replan,))
                                conn.commit()
                                st.success(f"O planejamento completo da SO {so_replan} foi excluído!")
                                time_sys.sleep(1.5)
                                st.rerun()

                            st.markdown("---")
                            st.write("**Ou apague apenas partes específicas:**")

                            df_wos_replan = wos_com_plano[wos_com_plano['so'] == so_replan]
                            wos_list_formatada = ["- Selecione -"] + [
                                f"{r['wo']} - {r['product_name'] if pd.notna(r['product_name']) else 'Desconhecido'} | Unidade: {r['unidade']}"
                                for _, r in df_wos_replan.iterrows()
                            ]

                            wo_und_replan = st.selectbox("2. Selecione a WO e Unidade para excluir:", wos_list_formatada, key="wo_und_replan")

                            if wo_und_replan != "- Selecione -":
                                if st.button("🗑️ Excluir Apenas Esta Alocação", use_container_width=True):
                                    parte_esq, parte_dir = wo_und_replan.split(" | Unidade: ")
                                    wo_excluir = parte_esq.split(" - ")[0].strip()
                                    und_excluir = parte_dir.strip()
                                    cursor.execute("DELETE FROM planejamento WHERE wo = %s AND unidade = %s", (wo_excluir, und_excluir))
                                    conn.commit()
                                    st.success("Planejamento específico excluído! A WO voltou para a lista de pendentes.")
                                    time_sys.sleep(1.5)
                                    st.rerun()
                    else:
                        st.info("Não há nenhum cronograma ativo para limpar.")

        with tab_aps_sim:
            st.info("🔒 **Modo Sandbox (Memória):** Todas as simulações abaixo rodam apenas em memória RAM para análise de impacto. Nenhum dado do Supabase é alterado.")

            # Inicializa listas temporárias de simulação na sessão
            if 'sim_novas_wos' not in st.session_state:
                st.session_state['sim_novas_wos'] = []
            if 'sim_ausencias' not in st.session_state:
                st.session_state['sim_ausencias'] = []
            if 'sim_extras_ops' not in st.session_state:
                st.session_state['sim_extras_ops'] = []
            if 'sim_overrides_so' not in st.session_state:
                st.session_state['sim_overrides_so'] = {}

            # Carrega base atual para os seletores
            df_sim_wos_db = pd.read_sql_query("""
                SELECT so, wo, linha, customer, product_name, qtde, horas_vendidas,
                       data_inicio_prevista, COALESCE(ordem_execucao, 1) as ordem_execucao,
                       COALESCE(prioridade, 2) as prioridade, COALESCE(max_ops, 1) as max_ops
                FROM projetos
                WHERE (UPPER(TRIM(status_producao)) != 'FINALIZADO' OR status_producao IS NULL)
            """, engine)
            df_sim_colabs_db = pd.read_sql_query(
                "SELECT matricula, nome, linha, data_admissao FROM colaboradores WHERE data_demissao IS NULL OR data_demissao = '' ORDER BY nome",
                engine
            )
            linhas_sim = sorted(df_sim_colabs_db['linha'].dropna().unique().tolist())

            col_s1, col_s2, col_s3 = st.columns(3)

            # 1. ENTRADA DE NOVO PROJETO FICTÍCIO
            with col_s1:
                with st.container(border=True):
                    st.markdown("#### ➕ 1. Novo Projeto (Fictício)")
                    sim_so = st.text_input("SO Simulada:", value="SIM-001", key="sim_in_so")
                    sim_linha = st.selectbox("Linha / Setor:", linhas_sim if linhas_sim else ["Geral"], key="sim_in_linha")
                    c_sh1, c_sh2 = st.columns(2)
                    sim_horas = c_sh1.number_input("Horas:", min_value=1.0, value=40.0, step=4.0, key="sim_in_horas")
                    sim_etapa = c_sh2.number_input("Etapa:", min_value=1, max_value=10, value=1, step=1, key="sim_in_etapa")
                    c_sh3, c_sh4 = st.columns(2)
                    sim_prio = c_sh3.selectbox("Prioridade:", ["1 - Urgente", "2 - Normal", "3 - Baixa"], index=0, key="sim_in_prio")
                    sim_max_ops = c_sh4.number_input("Máx Ops:", min_value=1, max_value=10, value=1, step=1, key="sim_in_maxops")
                    sim_dt_ini = st.date_input("Início Previsto:", value=date.today(), format="DD/MM/YYYY", key="sim_in_dt")

                    if st.button("Adicionar WO à Simulação", use_container_width=True, key="btn_add_sim_wo"):
                        prio_num = int(sim_prio.split(" - ")[0])
                        wo_num = f"{sim_so.strip()}-W{len(st.session_state['sim_novas_wos']) + 1}"
                        st.session_state['sim_novas_wos'].append({
                            'so': sim_so.strip(),
                            'wo': wo_num,
                            'linha': sim_linha,
                            'customer': 'SIMULAÇÃO',
                            'product_name': f'Cenário ({sim_linha})',
                            'qtde': 1,
                            'horas_vendidas': float(sim_horas),
                            'data_inicio_prevista': sim_dt_ini.strftime("%Y-%m-%d"),
                            'ordem_execucao': int(sim_etapa),
                            'prioridade': prio_num,
                            'max_ops': int(sim_max_ops)
                        })
                        st.rerun()

            # 2. ALTERAR PRAZO / PRIORIDADE DE PROJETO EXISTENTE
            with col_s2:
                with st.container(border=True):
                    st.markdown("#### ⏩ 2. Alterar Prazo / Prioridade")
                    sos_ativas_sim = sorted(df_sim_wos_db['so'].dropna().unique().tolist())
                    if sos_ativas_sim:
                        so_mod_sel = st.selectbox("Projeto (SO) Existente:", sos_ativas_sim, key="sim_mod_so")
                        nova_prio_sim = st.selectbox("Nova Prioridade:", ["1 - Urgente", "2 - Normal", "3 - Baixa"], index=0, key="sim_mod_prio")
                        nova_dt_sim = st.date_input("Nova Data de Início:", value=date.today(), format="DD/MM/YYYY", key="sim_mod_dt")
                        if st.button("Aplicar Ajuste na SO", use_container_width=True, key="btn_add_sim_mod"):
                            st.session_state['sim_overrides_so'][so_mod_sel] = {
                                'prioridade': int(nova_prio_sim.split(" - ")[0]),
                                'data_inicio_prevista': nova_dt_sim.strftime("%Y-%m-%d")
                            }
                            st.rerun()
                    else:
                        st.caption("Nenhuma SO ativa cadastrada.")

            # 3. INDISPONIBILIDADE OU REFORÇO DE EQUIPE
            with col_s3:
                with st.container(border=True):
                    st.markdown("#### 👥 3. Recursos (Ausência / Reforço)")
                    modo_rec = st.radio("Tipo de Ajuste:", ["Simular Ausência", "Adicionar Recurso Extra"], horizontal=True, key="sim_rec_modo")
                    if modo_rec == "Simular Ausência":
                        ops_sim_list = [f"{r['matricula']} - {r['nome']} ({r['linha']})" for _, r in df_sim_colabs_db.iterrows()]
                        op_aus_sel = st.selectbox("Operador Indisponível:", ops_sim_list if ops_sim_list else ["- Vazio -"], key="sim_aus_op")
                        c_au1, c_au2 = st.columns(2)
                        dt_aus_ini = c_au1.date_input("De:", value=date.today(), format="DD/MM/YYYY", key="sim_aus_ini")
                        dt_aus_fim = c_au2.date_input("Até:", value=date.today() + timedelta(days=5), format="DD/MM/YYYY", key="sim_aus_fim")
                        if st.button("Adicionar Ausência", use_container_width=True, key="btn_add_sim_aus"):
                            if op_aus_sel != "- Vazio -" and dt_aus_ini <= dt_aus_fim:
                                st.session_state['sim_ausencias'].append({
                                    'matricula': op_aus_sel.split(" - ")[0].strip(),
                                    'label': op_aus_sel,
                                    'inicio': dt_aus_ini,
                                    'fim': dt_aus_fim
                                })
                                st.rerun()
                    else:
                        linha_ext_sel = st.selectbox("Linha do Reforço:", linhas_sim if linhas_sim else ["Geral"], key="sim_ext_linha")
                        qtd_ext = st.number_input("Qtd. Operadores Extras:", min_value=1, max_value=10, value=1, step=1, key="sim_ext_qtd")
                        if st.button("Adicionar Reforço", use_container_width=True, key="btn_add_sim_ext"):
                            for k_ext in range(int(qtd_ext)):
                                idx_v = len(st.session_state['sim_extras_ops']) + 1
                                st.session_state['sim_extras_ops'].append({
                                    'matricula': f"SIM-TER-{idx_v}",
                                    'nome': f"EXTRA {idx_v} ({linha_ext_sel})",
                                    'linha': linha_ext_sel,
                                    'data_admissao': date.today().strftime("%Y-%m-%d")
                                })
                            st.rerun()

            # Resumo das alterações montadas no cenário
            tem_cenario = any([
                st.session_state['sim_novas_wos'],
                st.session_state['sim_overrides_so'],
                st.session_state['sim_ausencias'],
                st.session_state['sim_extras_ops']
            ])

            if tem_cenario:
                with st.expander("📋 Premissas Ativas neste Cenário", expanded=True):
                    if st.session_state['sim_novas_wos']:
                        st.markdown(f"**Novas WOs ({len(st.session_state['sim_novas_wos'])}):** " + ", ".join([f"{w['so']}/{w['linha']} ({w['horas_vendidas']}h, Et.{w['ordem_execucao']})" for w in st.session_state['sim_novas_wos']]))
                    if st.session_state['sim_overrides_so']:
                        st.markdown("**SOs Ajustadas:** " + ", ".join([f"{k} (Prio {v['prioridade']}, Início {v['data_inicio_prevista']})" for k, v in st.session_state['sim_overrides_so'].items()]))
                    if st.session_state['sim_ausencias']:
                        st.markdown("**Ausências Simuladas:** " + ", ".join([f"{a['label']} ({a['inicio'].strftime('%d/%m')} a {a['fim'].strftime('%d/%m')})" for a in st.session_state['sim_ausencias']]))
                    if st.session_state['sim_extras_ops']:
                        st.markdown(f"**Reforços de Equipe:** +{len(st.session_state['sim_extras_ops'])} operador(es) extra(s)")

            c_run1, c_run2, c_run3 = st.columns([2, 1, 1])
            fator_sim = c_run1.slider("Margem de Segurança da Simulação (%):", 0, 50, 10, 5, key="sl_fator_sim")
            btn_rodar_sim = c_run2.button("🧪 Rodar Simulação", type="primary", use_container_width=True, key="btn_exec_sim")
            if c_run3.button("🔄 Limpar Cenário", use_container_width=True, key="btn_limpar_sim"):
                st.session_state['sim_novas_wos'] = []
                st.session_state['sim_ausencias'] = []
                st.session_state['sim_extras_ops'] = []
                st.session_state['sim_overrides_so'] = {}
                st.session_state.pop('sim_resultado', None)
                st.rerun()

            if btn_rodar_sim:
                with st.spinner("Comparando Cenário Base vs. Cenário Simulado em memória..."):
                    cursor.execute("SELECT data FROM feriados")
                    feriados_sim = {str(r[0]).strip() for r in cursor.fetchall()}

                    df_ferias_sim = pd.read_sql_query("SELECT matricula, data_inicio, data_fim FROM ferias_colaboradores", engine)
                    ferias_base = set()
                    for _, vf in df_ferias_sim.iterrows():
                        m_f = str(vf['matricula']).strip()
                        try:
                            d1 = pd.to_datetime(vf['data_inicio']).date()
                            d2 = pd.to_datetime(vf['data_fim']).date()
                            for k_d in range((d2 - d1).days + 1):
                                ferias_base.add((m_f, d1 + timedelta(days=k_d)))
                        except:
                            pass

                    df_aus_sim = pd.read_sql_query(
                        "SELECT matricula, data_registro, SUM(horas_normais) as h_aus FROM apontamentos WHERE tipo IN ('Atestado / Justificada', 'Falta/Atraso') GROUP BY matricula, data_registro",
                        engine
                    )
                    aus_base = {}
                    for _, ra in df_aus_sim.iterrows():
                        try:
                            dt_a = pd.to_datetime(ra['data_registro'], format="%d/%m/%Y").strftime("%Y-%m-%d")
                            aus_base[(str(ra['matricula']).strip(), dt_a)] = float(ra['h_aus'] or 0.0)
                        except:
                            pass

                    df_params_sim = pd.read_sql_query(
                        "SELECT data_inicio, data_fim, carga_seg_qui, carga_sexta FROM parametros_jornada ORDER BY data_inicio DESC",
                        engine
                    )

                    # 1. CENÁRIO BASE (Replanejamento limpo das OPs ativas atuais)
                    df_plan_vazio = pd.DataFrame(columns=['data_planejada', 'matricula', 'so', 'wo', 'unidade', 'horas_planejadas'])
                    df_base_res, _ = executar_motor_alocacao_automatica(
                        df_wos_alvo=df_sim_wos_db,
                        df_colabs=df_sim_colabs_db,
                        df_plan_existente=df_plan_vazio,
                        feriados_set=feriados_sim,
                        ferias_set=ferias_base,
                        ausencias_dict=aus_base,
                        df_params_jornada=df_params_sim,
                        fator_seguranca_pct=fator_sim,
                        horizonte_dias=180
                    )

                    # 2. CENÁRIO SIMULADO (Com novas WOs, overrides, ausências e reforços)
                    df_wos_sim = df_sim_wos_db.copy()
                    for so_ov, ov_vals in st.session_state['sim_overrides_so'].items():
                        mask_ov = df_wos_sim['so'] == so_ov
                        df_wos_sim.loc[mask_ov, 'prioridade'] = ov_vals['prioridade']
                        df_wos_sim.loc[mask_ov, 'data_inicio_prevista'] = ov_vals['data_inicio_prevista']

                    if st.session_state['sim_novas_wos']:
                        df_wos_sim = pd.concat([df_wos_sim, pd.DataFrame(st.session_state['sim_novas_wos'])], ignore_index=True)

                    df_colabs_sim = df_sim_colabs_db.copy()
                    if st.session_state['sim_extras_ops']:
                        df_colabs_sim = pd.concat([df_colabs_sim, pd.DataFrame(st.session_state['sim_extras_ops'])], ignore_index=True)

                    ferias_sim_run = set(ferias_base)
                    for aus_item in st.session_state['sim_ausencias']:
                        for k_a in range((aus_item['fim'] - aus_item['inicio']).days + 1):
                            ferias_sim_run.add((aus_item['matricula'], aus_item['inicio'] + timedelta(days=k_a)))

                    df_sim_res, alertas_sim = executar_motor_alocacao_automatica(
                        df_wos_alvo=df_wos_sim,
                        df_colabs=df_colabs_sim,
                        df_plan_existente=df_plan_vazio,
                        feriados_set=feriados_sim,
                        ferias_set=ferias_sim_run,
                        ausencias_dict=aus_base,
                        df_params_jornada=df_params_sim,
                        fator_seguranca_pct=fator_sim,
                        horizonte_dias=180
                    )

                    st.session_state['sim_resultado'] = (df_base_res, df_sim_res, alertas_sim)

            # EXIBIÇÃO DO IMPACTO (ANTES vs DEPOIS)
            if 'sim_resultado' in st.session_state:
                df_b_res, df_s_res, alertas_s = st.session_state['sim_resultado']
                for al_s in alertas_s:
                    st.warning(al_s)

                if not df_s_res.empty:
                    fim_base = df_b_res.groupby('so')['data_planejada'].max().reset_index().rename(columns={'data_planejada': 'Fim_Base'}) if not df_b_res.empty else pd.DataFrame(columns=['so', 'Fim_Base'])
                    fim_sim = df_s_res.groupby('so').agg(
                        Inicio_Sim=('data_planejada', 'min'),
                        Fim_Sim=('data_planejada', 'max'),
                        Horas_Sim=('horas_planejadas', 'sum')
                    ).reset_index()

                    df_comp = pd.merge(fim_sim, fim_base, on='so', how='outer')
                    df_comp['dt_b'] = pd.to_datetime(df_comp['Fim_Base'], errors='coerce')
                    df_comp['dt_s'] = pd.to_datetime(df_comp['Fim_Sim'], errors='coerce')
                    df_comp['Impacto (Dias)'] = (df_comp['dt_s'] - df_comp['dt_b']).dt.days

                    atrasados = df_comp[df_comp['Impacto (Dias)'] > 0]
                    adiantados = df_comp[df_comp['Impacto (Dias)'] < 0]
                    maior_atraso = int(atrasados['Impacto (Dias)'].max()) if not atrasados.empty else 0

                    km1, km2, km3, km4 = st.columns(4)
                    km1.metric("Projetos Atrasados", len(atrasados), delta=f"+{maior_atraso}d máx." if maior_atraso > 0 else "Sem atraso", delta_color="inverse")
                    km2.metric("Projetos Adiantados", len(adiantados))
                    km3.metric("Carga Total Simulada", f"{df_s_res['horas_planejadas'].sum():.0f}h")
                    km4.metric("Operadores Envolvidos", df_s_res['matricula'].nunique())

                    st.markdown("#### 📊 Comparativo de Prazos por Projeto (Antes vs. Depois)")
                    df_comp_view = padronizar_datas_para_tela(df_comp.copy(), ['Fim_Base', 'Inicio_Sim', 'Fim_Sim'])
                    df_comp_view['Status Impacto'] = df_comp['Impacto (Dias)'].apply(
                        lambda x: "🆕 Novo Projeto" if pd.isna(x) else (f"🔴 +{int(x)} dias" if x > 0 else (f"🟢 {int(x)} dias" if x < 0 else "⚪ Sem impacto"))
                    )
                    st.dataframe(
                        df_comp_view[['so', 'Fim_Base', 'Inicio_Sim', 'Fim_Sim', 'Horas_Sim', 'Status Impacto']].rename(columns={
                            'so': 'SO', 'Fim_Base': 'Término Atual', 'Inicio_Sim': 'Início Simulado',
                            'Fim_Sim': 'Término Simulado', 'Horas_Sim': 'Horas (h)'
                        }),
                        width="stretch",
                        hide_index=True
                    )

                    # Gantt do Cenário Simulado
                    df_g_sim = df_s_res.groupby(['so', 'wo', 'linha', 'ordem_execucao', 'operador'], as_index=False).agg(
                        Inicio=('data_planejada', 'min'),
                        Fim=('data_planejada', 'max'),
                        Horas=('horas_planejadas', 'sum')
                    )
                    df_g_sim['start_dt'] = pd.to_datetime(df_g_sim['Inicio'])
                    df_g_sim['end_dt'] = pd.to_datetime(df_g_sim['Fim']) + pd.Timedelta(hours=23, minutes=59)
                    df_g_sim['Raia'] = "[" + df_g_sim['linha'] + "] " + df_g_sim['operador'].apply(lambda x: str(x).split()[0])

                    fig_sim = px.timeline(
                        df_g_sim, x_start="start_dt", x_end="end_dt", y="Raia", color="so",
                        hover_data=['wo', 'ordem_execucao', 'Horas'],
                        title="Gantt do Cenário Simulado (Memória - Não Gravado)"
                    )
                    fig_sim.update_yaxes(autorange="reversed", title="")
                    fig_sim.update_layout(height=max(350, len(df_g_sim['Raia'].unique()) * 36), margin=dict(t=40, b=20))
                    st.plotly_chart(fig_sim, use_container_width=True, key="gantt_simulador_aps")

                    # Exportar Simulação para Excel
                    out_sim = io.BytesIO()
                    with pd.ExcelWriter(out_sim, engine='openpyxl') as writer:
                        df_comp_view[['so', 'Fim_Base', 'Inicio_Sim', 'Fim_Sim', 'Horas_Sim', 'Status Impacto']].to_excel(
                            writer, index=False, sheet_name='Impacto_Prazos'
                        )
                        df_s_exp = padronizar_datas_para_tela(df_s_res.copy(), ['data_planejada'])
                        df_s_exp.to_excel(writer, index=False, sheet_name='Alocacao_Simulada')
                        for s_name in writer.sheets:
                            ws = writer.sheets[s_name]
                            for col in ws.columns:
                                max_len = max(len(str(c.value or "")) for c in col)
                                ws.column_dimensions[col[0].column_letter].width = min(max_len + 4, 45)

                    st.download_button(
                        label="📥 Baixar Relatório da Simulação (.xlsx)",
                        data=out_sim.getvalue(),
                        file_name=f"Simulacao_Cenario_PCP_{date.today().strftime('%Y%m%d')}.xlsx",
                        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        use_container_width=True,
                        key="dl_sim_aps_xlsx"
                    )
                else:
                    st.warning("O cenário simulado não gerou alocações.")

        st.markdown("---")

    # A PARTIR DAQUI SÃO OS GRÁFICOS SOLICITADOS (RODAM LIVREMENTE EM MODOS ADMIN E VIEW)
    st.markdown("### 📊 Gráfico de Gantt do Chão de Fábrica (Visão Limpa por Projeto)")
    st.write("Linhas de montagem separadas por sombreamento cinza contínuo. Passe o mouse sobre as raias para ver o detalhamento completo.")
    
    df_lucy_gantt_check = pd.read_sql_query("SELECT lucy_month, MIN(start_date) as start_date, MAX(end_date) as end_date FROM calendario_lucy GROUP BY lucy_month ORDER BY MIN(start_date) DESC", engine)
    
    mes_escolhido = None
    data_ini_gantt, data_fim_gantt = None, None
    
    if not df_lucy_gantt_check.empty and df_lucy_gantt_check['lucy_month'].iloc[0] is not None:
        meses_gantt_list = [f"{r['lucy_month']} (De {pd.to_datetime(r['start_date']).strftime('%d/%m/%Y')} a {pd.to_datetime(r['end_date']).strftime('%d/%m/%Y')})" for _, r in df_lucy_gantt_check.iterrows()]
        
        # --- NOVO: Lógica para encontrar o mês atual ---
        hoje_data = date.today()
        idx_mes_atual = 1 # O índice 0 será o "Ver Tudo", então começamos no 1
        for i, r in df_lucy_gantt_check.iterrows():
            d_ini = pd.to_datetime(r['start_date']).date()
            d_fim = pd.to_datetime(r['end_date']).date()
            if d_ini <= hoje_data <= d_fim:
                idx_mes_atual = i + 1 
                break
        # ----------------------------------------------
        
        col_fil_g1, col_fil_g2 = st.columns(2)
        with col_fil_g1:
            mes_gantt_sel = st.selectbox("Filtrar Período do Cronograma:", ["Ver Tudo"] + meses_gantt_list, index=idx_mes_atual, key="sb_gantt_mes")
        
        if mes_gantt_sel != "Ver Tudo":
            idx_g = meses_gantt_list.index(mes_gantt_sel)
            data_ini_gantt = pd.to_datetime(df_lucy_gantt_check['start_date'].iloc[idx_g]).strftime("%Y-%m-%d")
            data_fim_gantt = pd.to_datetime(df_lucy_gantt_check['end_date'].iloc[idx_g]).strftime("%Y-%m-%d")
            query_gantt = f"""
                SELECT p.data_planejada, c.nome as operador, c.linha as linha, p.so, p.wo, p.unidade, p.horas_planejadas, pr.customer, pr.product_name 
                FROM planejamento p 
                LEFT JOIN colaboradores c ON p.matricula = c.matricula 
                LEFT JOIN projetos pr ON p.wo = pr.wo 
                WHERE p.data_planejada BETWEEN '{data_ini_gantt}' AND '{data_fim_gantt}'
            """
        else:
            data_ini_gantt = "2020-01-01"
            query_gantt = """
                SELECT p.data_planejada, c.nome as operador, c.linha as linha, p.so, p.wo, p.unidade, p.horas_planejadas, pr.customer, pr.product_name 
                FROM planejamento p 
                LEFT JOIN colaboradores c ON p.matricula = c.matricula 
                LEFT JOIN projetos pr ON p.wo = pr.wo
            """
    else:
        col_fil_g1, col_fil_g2 = st.columns(2)
        with col_fil_g1:
            mes_gantt_sel = st.date_input("Visualizar a partir de:", date.today(), key="dt_gantt_fallback")
        data_ini_gantt = mes_gantt_sel.strftime("%Y-%m-%d")
        query_gantt = f"""
            SELECT p.data_planejada, c.nome as operador, c.linha as linha, p.so, p.wo, p.unidade, p.horas_planejadas, pr.customer, pr.product_name 
            FROM planejamento p 
            LEFT JOIN colaboradores c ON p.matricula = c.matricula 
            LEFT JOIN projetos pr ON p.wo = pr.wo 
            WHERE p.data_planejada >= '{data_ini_gantt}'
        """
        
    df_gantt_raw = pd.read_sql_query(query_gantt, engine)
    
    ferias_rows = []
    ferias_df = pd.read_sql_query("SELECT f.matricula, c.nome as operador, c.linha, f.data_inicio, f.data_fim FROM ferias_colaboradores f JOIN colaboradores c ON f.matricula = c.matricula", engine)
    for _, r in ferias_df.iterrows():
        try:
            start = pd.to_datetime(r['data_inicio'])
            end = pd.to_datetime(r['data_fim'])
            for n in range(int((end - start).days) + 1):
                dt = (start + timedelta(days=n)).strftime("%Y-%m-%d")
                ferias_rows.append({'data_planejada': dt, 'operador': r['operador'], 'linha': r['linha'], 'so': '⏸️ AFASTAMENTO', 'wo': '🏖️ FÉRIAS', 'unidade': '-', 'horas_planejadas': 8.0, 'customer': '-', 'product_name': '-'})
        except: pass

    ausencias_df = pd.read_sql_query("SELECT a.data_registro, a.operador, c.linha, a.tipo, a.atividade, a.horas_normais FROM apontamentos a JOIN colaboradores c ON a.matricula = c.matricula WHERE a.tipo IN ('Atestado / Justificada', 'Falta/Atraso')", engine)
    ausencia_rows = []
    for _, r in ausencias_df.iterrows():
        try:
            dt = pd.to_datetime(r['data_registro'], format="%d/%m/%Y").strftime("%Y-%m-%d")
            wo_text = "🕒 Banco de Horas" if r['atividade'] == 'Banco de Horas' else f"⚕️ {r['atividade']}"
            ausencia_rows.append({'data_planejada': dt, 'operador': r['operador'], 'linha': r['linha'], 'so': '⏸️ AFASTAMENTO', 'wo': wo_text, 'unidade': '-', 'horas_planejadas': r['horas_normais'], 'customer': '-', 'product_name': '-'})
        except: pass

    if ferias_rows or ausencia_rows:
        df_extras = pd.DataFrame(ferias_rows + ausencia_rows)
        if 'data_fim_gantt' in locals() and data_fim_gantt:
            df_extras = df_extras[(df_extras['data_planejada'] >= data_ini_gantt) & (df_extras['data_planejada'] <= data_fim_gantt)]
        else:
            df_extras = df_extras[df_extras['data_planejada'] >= data_ini_gantt]
        df_gantt_raw = pd.concat([df_gantt_raw, df_extras], ignore_index=True)
    
    with col_fil_g2:
        if not df_gantt_raw.empty:
            df_valid_sos = df_gantt_raw[df_gantt_raw['so'] != '⏸️ AFASTAMENTO'][['so', 'customer']].drop_duplicates()
            lista_isolamento = ["- Mostrar Todos os Projetos (Fábrica) -"] + sorted([f"{r['so']} - {r['customer'] if pd.notna(r['customer']) else 'Desconhecido'}" for _, r in df_valid_sos.iterrows()])
            
            # ADICIONADA A KEY AQUI PARA PARAR O CONGELAMENTO
            so_iso_sel = st.selectbox("🔍 Isolar Caminho de um Projeto (SO):", lista_isolamento, key="so_iso_sel_gantt_filtro")
            
            if so_iso_sel != "- Mostrar Todos os Projetos (Fábrica) -":
                so_clean_iso = so_iso_sel.split(" - ")[0].strip()
                
                # 1. Identifica quais operadores estão alocados neste projeto específico
                ops_do_projeto = df_gantt_raw[df_gantt_raw['so'] == so_clean_iso]['operador'].unique()
                
                # 2. Filtra o Gantt para mostrar apenas o projeto E as ausências exclusivas dessa equipe
                df_gantt_raw = df_gantt_raw[
                    (df_gantt_raw['so'] == so_clean_iso) | 
                    ((df_gantt_raw['so'] == '⏸️ AFASTAMENTO') & (df_gantt_raw['operador'].isin(ops_do_projeto)))
                ]
        else:
            st.selectbox("🔍 Isolar Caminho de um Projeto (SO):", ["- Sem Planejamentos Ativos -"], disabled=True, key="so_iso_sel_gantt_filtro_vazio")
            
    if not df_gantt_raw.empty:
        df_overlap = df_gantt_raw.groupby(['operador', 'data_planejada']).size().reset_index(name='count')
        ops_sobrepostos = df_overlap[df_overlap['count'] > 1]['operador'].unique()
        if len(ops_sobrepostos) > 0:
            nomes_alerta = [op.split()[0] for op in ops_sobrepostos]
            st.warning(f"⚠️ Atenção: Detectamos choque de agenda para {', '.join(set(nomes_alerta))}. Há mais de uma ordem planejada para o mesmo dia, as barras aparecerão sobrepostas para indicar o conflito.")

        df_gantt_raw['Primeiro_Nome'] = df_gantt_raw['operador'].apply(lambda x: str(x).split()[0] if pd.notna(x) else "")
        df_gantt_raw['data_dt'] = pd.to_datetime(df_gantt_raw['data_planejada'], errors='coerce')
        df_gantt_raw = df_gantt_raw.dropna(subset=['data_dt']) # Limpa erros antes de desenhar
        df_gantt_raw['linha'] = df_gantt_raw['linha'].fillna("Sem Setor Cadastrado")
        
        df_gant = df_gantt_raw.groupby(['operador', 'Primeiro_Nome', 'linha', 'so', 'wo', 'unidade']).agg(
            start_date=('data_dt', 'min'),
            end_date=('data_dt', 'max'),
            total_horas=('horas_planejadas', 'sum')
        ).reset_index()
        
        df_gant['start_date'] = pd.to_datetime(df_gant['start_date']).dt.normalize()
        df_gant['Fim'] = pd.to_datetime(df_gant['end_date']).dt.normalize() + pd.Timedelta(hours=23, minutes=59, seconds=59)
        
        df_gant['Data Inicio BR'] = df_gant['start_date'].dt.strftime('%d/%m/%Y')
        df_gant['Data Fim BR'] = df_gant['end_date'].dt.strftime('%d/%m/%Y')
        df_gant['Identificacao'] = df_gant['so'] + " [" + df_gant['unidade'] + "]"
        
        df_gant = df_gant.sort_values(by=['linha', 'operador', 'start_date']).reset_index(drop=True)
        
        lanes = {}
        lane_assignments = []
        for i, row in df_gant.iterrows():
            op = row['operador']
            start = row['start_date']
            
            if op not in lanes:
                lanes[op] = []
            
            assigned_lane = 0
            lane_found = False
            for l_idx, end_date in enumerate(lanes[op]):
                if start > end_date: 
                    assigned_lane = l_idx
                    lanes[op][l_idx] = row['Fim']
                    lane_found = True
                    break
                    
            if not lane_found:
                assigned_lane = len(lanes[op])
                lanes[op].append(row['Fim'])
                
            lane_assignments.append(assigned_lane)

        df_gant['lane'] = lane_assignments
        df_gant['Eixo_Y_Unico'] = df_gant['operador'] + df_gant['lane'].apply(lambda x: '\u200b' * x)

        cursor.execute("SELECT DISTINCT so FROM projetos")
        todas_sos = [r[0] for r in cursor.fetchall() if r[0]]
        cursor.execute("SELECT DISTINCT so FROM planejamento")
        todas_sos += [r[0] for r in cursor.fetchall() if r[0]]
        todas_sos = sorted(list(set(todas_sos)))
        
        # 🎨 SUPER PALETA: Combina várias paletas para gerar 74 cores únicas antes de repetir
        super_paleta = px.colors.qualitative.Alphabet + px.colors.qualitative.Light24 + px.colors.qualitative.Dark24
        
        color_discrete_map = {so: super_paleta[i % len(super_paleta)] for i, so in enumerate(todas_sos)}
        color_discrete_map['⏸️ AFASTAMENTO'] = '#6c757d' 

        fig_gantt_final = px.timeline(
            df_gant, x_start="start_date", x_end="Fim", y="Eixo_Y_Unico", color="so",
            hover_name="Identificacao", title="Gantt Avançado Lucy Group (Com Sub-Raias de Conflito)",
            custom_data=['Data Inicio BR', 'Data Fim BR', 'total_horas', 'linha', 'wo'],
            color_discrete_map=color_discrete_map
        )
        
        fig_gantt_final.update_traces(
            hovertemplate="<b>%{hovertext}</b><br><br>Setor: %{customdata[3]}<br>WO: %{customdata[4]}<br>Prazo: %{customdata[0]} até %{customdata[1]}<br>Carga de Trabalho: %{customdata[2]:.2f}h Período<extra></extra>",
            marker_line_color='rgb(8,48,107)', marker_line_width=1.5, opacity=0.9
        )
        
        ordered_raias = list(df_gant['Eixo_Y_Unico'].unique())[::-1] 
        ticktexts = []
        for raia in ordered_raias:
            if not raia.endswith('\u200b'):
                row_info = df_gant[df_gant['Eixo_Y_Unico'] == raia].iloc[0]
                ticktexts.append(f"[{row_info['linha']}] {row_info['Primeiro_Nome']}")
            else:
                ticktexts.append("")

        fig_gantt_final.update_yaxes(categoryorder="array", categoryarray=ordered_raias, tickvals=ordered_raias, ticktext=ticktexts, title="")
        
        fig_gantt_final.update_xaxes(title="Período Cronograma (Dias)")
        
        fig_gantt_final.update_layout(
            legend=dict(orientation="h", yanchor="top", y=-0.25, xanchor="center", x=0.5, title="Identificação de Cores por Projeto"),
            height=max(450, len(ordered_raias) * 42),
            width=1400, 
            margin=dict(l=10, r=20, t=40, b=80)
        )
        
        unique_setores = df_gant['linha'].unique()
        tons_cinza = ["#ffffff", "#f1f3f5", "#e9ecef", "#dee2e6", "#ced4da"]
        
        op_to_idx = {op: i for i, op in enumerate(ordered_raias)}
        
        for k, set_nome in enumerate(unique_setores):
            fatiamento_setor = df_gant[df_gant['linha'] == set_nome]
            raias_do_setor = fatiamento_setor['Eixo_Y_Unico'].unique()
            
            if len(raias_do_setor) > 0:
                idxs = [op_to_idx[op] for op in raias_do_setor if op in op_to_idx]
                if idxs:
                    min_idx = min(idxs)
                    max_idx = max(idxs)
                    cor_bloco = tons_cinza[k % len(tons_cinza)]
                    
                    fig_gantt_final.add_hrect(
                        y0=min_idx - 0.5, y1=max_idx + 0.5, 
                        fillcolor=cor_bloco, opacity=1.0, layer="below", line_width=0
                    )
                    
                    mid_lane = ordered_raias[int((min_idx + max_idx) / 2)]
                    fig_gantt_final.add_annotation(
                        x=0.005, xref="paper", xanchor="left", y=mid_lane, yref="y",
                        text=f"🏢 <b>{set_nome}</b>", showarrow=False,
                        font=dict(size=13, color="#004a99"), bgcolor="rgba(255,255,255,0.85)", borderpad=4
                    )
                
        st.plotly_chart(fig_gantt_final, width='content', config={'scrollZoom': True}, key="chart_gantt_mes_lucy")
        
        with st.expander("Ver Tabela Estruturada de Alocação"):
            df_export = df_gantt_raw[df_gantt_raw['so'] != '⏸️ AFASTAMENTO'].copy()
            df_export = padronizar_datas_para_tela(df_export, ['data_planejada'])
            
            cols_map = {
                'data_planejada': 'Data Planejada',
                'linha': 'Linha de Produção',
                'operador': 'Operador',
                'so': 'Sales Order (SO)',
                'customer': 'Cliente',
                'wo': 'Work Order (WO)',
                'product_name': 'Produto',
                'unidade': 'Unidade',
                'horas_planejadas': 'Horas Planejadas'
            }
            
            df_export = df_export[[c for c in cols_map.keys() if c in df_export.columns]].rename(columns=cols_map)
            df_export = df_export.sort_values(by=['Data Planejada', 'Linha de Produção', 'Operador'])
            
            st.dataframe(df_export, width="stretch")
            
            output_plan = io.BytesIO()
            with pd.ExcelWriter(output_plan, engine='openpyxl') as writer:
                df_export.to_excel(writer, index=False, sheet_name='Cronograma_PCP')
                
            st.download_button(
                label="📥 Baixar Tabela em Excel (.xlsx)", 
                data=output_plan.getvalue(), 
                file_name=f"Cronograma_PCP_{date.today().strftime('%Y%m%d')}.xlsx", 
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                width="stretch"
            )
            
    else:
        # --- NOVO: Desenha um gráfico vazio se não houver planejamento ---
        fig_gantt_vazio = go.Figure()
        fig_gantt_vazio.update_layout(
            title="Gantt Avançado Lucy Group (Sem planejamento no período)",
            xaxis_title="Período Cronograma (Dias)",
            yaxis=dict(showgrid=False, showticklabels=False, zeroline=False),
            height=200,
            margin=dict(l=10, r=20, t=40, b=20),
            plot_bgcolor="#f5f7f9"
        )
        st.plotly_chart(fig_gantt_vazio, use_container_width=True, key="chart_gantt_vazio")
        st.info("Nenhuma alocação ou apontamento de horas encontrado para o mês/filtro selecionado.")
        
    st.markdown("---")

    # ⚖️ BALANÇO DE CAPACIDADE VS DEMANDA
    st.markdown("### ⚖️ Balanço de Capacidade vs. Demanda (Ocupação do Período)")
    st.write("Visão estratégica para tomada de decisão: Aprovação de Horas Extras vs. Liberação de Banco de Horas.")
        
    if 'data_ini_gantt' in locals() and data_ini_gantt:
        dt_start_cap = pd.to_datetime(data_ini_gantt).date()
        if 'data_fim_gantt' in locals() and data_fim_gantt:
            dt_end_cap = pd.to_datetime(data_fim_gantt).date()
        else:
            dt_end_cap = dt_start_cap + timedelta(days=30)
            
        date_list_cap = [dt_start_cap + timedelta(days=x) for x in range((dt_end_cap - dt_start_cap).days + 1)]
        
        df_colabs_ativos_bal = pd.read_sql_query("SELECT matricula, nome, linha, data_admissao, data_demissao FROM colaboradores WHERE data_demissao IS NULL OR data_demissao = ''", engine)
        df_ferias_bal = pd.read_sql_query("SELECT matricula, data_inicio, data_fim FROM ferias_colaboradores", engine)
        
        cursor.execute("SELECT data FROM feriados")
        feriados_bd_bal = [r[0] for r in cursor.fetchall()]

        df_ap_bh = pd.read_sql_query("SELECT matricula, data_registro, atividade, horas_normais, saldo_bh FROM apontamentos WHERE atividade LIKE '%%Banco de Horas%%'", engine)
        df_ap_bh['data_dt'] = pd.to_datetime(df_ap_bh['data_registro'], format='%d/%m/%Y', errors='coerce').dt.date
        df_ap_bh = df_ap_bh[(df_ap_bh['data_dt'] >= dt_start_cap) & (df_ap_bh['data_dt'] <= dt_end_cap)]
        df_ap_bh = pd.merge(df_ap_bh, df_colabs_ativos_bal[['matricula', 'linha']], on='matricula', how='inner')
        df_ap_bh['vinculo'] = df_ap_bh['matricula'].apply(classificar_vinculo)
        df_ap_bh['bh_desconto'] = df_ap_bh.apply(lambda r: float(r['horas_normais']) if float(r['horas_normais'] or 0) > 0 else abs(float(r['saldo_bh'] or 0)), axis=1)
        
        bh_desconto_linha = df_ap_bh.groupby('linha')['bh_desconto'].sum().to_dict()
        bh_desconto_cont_linha = df_ap_bh[df_ap_bh['vinculo'] == 'Contratado'].groupby('linha')['bh_desconto'].sum().to_dict()
        bh_desconto_terc_linha = df_ap_bh[df_ap_bh['vinculo'] == 'Terceiro'].groupby('linha')['bh_desconto'].sum().to_dict()
        
        cap_linha_cont, cap_linha_terc = {}, {}
        
        for _, colab in df_colabs_ativos_bal.iterrows():
            linha_op = colab['linha'] if pd.notna(colab['linha']) and colab['linha'].strip() != '' else 'Sem Setor'
            if linha_op not in cap_linha_cont:
                cap_linha_cont[linha_op] = 0.0
                cap_linha_terc[linha_op] = 0.0
            
            mat = colab['matricula']
            vinculo_op = classificar_vinculo(mat)
            d_adm = pd.to_datetime(colab['data_admissao'], format='%Y-%m-%d', errors='coerce').date() if pd.notna(colab['data_admissao']) and str(colab['data_admissao']).strip() != '' else date.min
            
            for d in date_list_cap:
                if d < d_adm: continue
                is_feriado = d.strftime("%Y-%m-%d") in feriados_bd_bal or d.weekday() == 6
                em_ferias = False
                filtro_f = df_ferias_bal[df_ferias_bal['matricula'] == mat]
                for _, vf in filtro_f.iterrows():
                    try:
                        if pd.to_datetime(vf['data_inicio']).date() <= d <= pd.to_datetime(vf['data_fim']).date():
                            em_ferias = True
                            break
                    except: pass
                if not (is_feriado or em_ferias):
                    c_sq, c_sx, _, _ = obter_parametros_dia(conn, d)
                    h_dia = c_sq if d.weekday() <= 3 else (c_sx if d.weekday() == 4 else 0.0)
                    if vinculo_op == "Contratado":
                        cap_linha_cont[linha_op] += h_dia
                    else:
                        cap_linha_terc[linha_op] += h_dia

        # Aplica o desconto de Banco de Horas separadamente por vínculo
        for linha in cap_linha_cont:
            cap_linha_cont[linha] = max(0, cap_linha_cont[linha] - bh_desconto_cont_linha.get(linha, 0.0))
            cap_linha_terc[linha] = max(0, cap_linha_terc[linha] - bh_desconto_terc_linha.get(linha, 0.0))
        
        cap_total_cont = sum(cap_linha_cont.values())
        cap_total_terc = sum(cap_linha_terc.values())
        cap_total_fabrica = cap_total_cont + cap_total_terc

        if not df_gantt_raw.empty:
            df_plan_clean = df_gantt_raw[df_gantt_raw['so'] != '⏸️ AFASTAMENTO']
            df_plan_agrupado = df_plan_clean.groupby('linha')['horas_planejadas'].sum().reset_index()
            total_plan_fabrica = df_plan_clean['horas_planejadas'].sum()
        else:
            df_plan_agrupado = pd.DataFrame(columns=['linha', 'horas_planejadas'])
            total_plan_fabrica = 0.0
            
        df_capacidade = pd.DataFrame({
            'linha': list(cap_linha_cont.keys()),
            'cap_contratados': list(cap_linha_cont.values()),
            'cap_terceiros': [cap_linha_terc[l] for l in cap_linha_cont.keys()]
        })
        df_capacidade['capacidade_h'] = df_capacidade['cap_contratados'] + df_capacidade['cap_terceiros']
        df_bh_desconto = pd.DataFrame(list(bh_desconto_linha.items()), columns=['linha', 'banco_horas'])
        
        df_balanco = pd.merge(df_capacidade, df_plan_agrupado, on='linha', how='left').fillna(0)
        df_balanco = pd.merge(df_balanco, df_bh_desconto, on='linha', how='left').fillna(0)
        
        df_balanco['ocupacao_pct'] = ((df_balanco['horas_planejadas'] / df_balanco['capacidade_h']) * 100).fillna(0)
        df_balanco['saldo_h'] = df_balanco['capacidade_h'] - df_balanco['horas_planejadas']
        
        ocup_global_pct = (total_plan_fabrica / cap_total_fabrica * 100) if cap_total_fabrica > 0 else 0
        saldo_global = cap_total_fabrica - total_plan_fabrica
        
        col_m1, col_m2, col_m3, col_m4, col_m5 = st.columns(5)
        col_m1.metric("Cap. Total Líquida", f"{cap_total_fabrica:.0f}h")
        col_m2.metric("Cap. Contratados", f"{cap_total_cont:.0f}h")
        col_m3.metric("Cap. Terceiros", f"{cap_total_terc:.0f}h")
        col_m4.metric("Horas Planejadas", f"{total_plan_fabrica:.0f}h", delta=f"Saldo: {saldo_global:.0f}h", delta_color="normal" if saldo_global >= 0 else "inverse")
        col_m5.metric("Ocupação Global", f"{ocup_global_pct:.1f}%")
        
        df_balanco = df_balanco.sort_values('ocupacao_pct', ascending=False)
        
        fig_bal = go.Figure()
        fig_bal.add_trace(go.Bar(x=df_balanco['linha'], y=df_balanco['cap_contratados'], name='Cap. Contratados', marker_color='#28a745', offsetgroup=0))
        fig_bal.add_trace(go.Bar(x=df_balanco['linha'], y=df_balanco['cap_terceiros'], name='Cap. Terceiros', marker_color='#20c997', offsetgroup=0, base=df_balanco['cap_contratados']))
        fig_bal.add_trace(go.Bar(x=df_balanco['linha'], y=df_balanco['banco_horas'], name='Folga / BH', marker_color='#85e0a3', offsetgroup=0, base=df_balanco['capacidade_h']))
        fig_bal.add_trace(go.Bar(x=df_balanco['linha'], y=df_balanco['horas_planejadas'], name='Demanda Planejada', marker_color='#004a99', offsetgroup=1, base=0))
        
        fig_bal.update_layout(barmode='group', title="Gargalos e Ociosidade por Setor (Contratados vs. Terceiros)", yaxis_title="Horas", height=350, margin=dict(t=30, b=10))
        st.plotly_chart(fig_bal, width="stretch", key="bar_balanco_capacidade")
        
    else:
        st.info("Selecione um período no filtro do Gantt para visualizar o balanço de capacidade.")

    st.markdown("---")
    
    # 🎯 QUADRO DE ADERÊNCIA OPERACIONAL
    st.markdown("### 🎯 Quadro de Aderência Operacional: Capacidade vs Planejado vs Realizado")
    st.write("Visão consolidada cruzando a meta de carga do sistema com os apontamentos reais de produção na fábrica.")
        
    if 'data_ini_gantt' in locals() and data_ini_gantt:
        if 'data_fim_gantt' in locals() and data_fim_gantt:
            df_plan_rel = pd.read_sql_query(f"SELECT data_planejada, matricula, wo, unidade, horas_planejadas FROM planejamento WHERE data_planejada BETWEEN '{data_ini_gantt}' AND '{data_fim_gantt}'", engine)
        else:
            df_plan_rel = pd.read_sql_query(f"SELECT data_planejada, matricula, wo, unidade, horas_planejadas FROM planejamento WHERE data_planejada >= '{data_ini_gantt}'", engine)
    else:
        df_plan_rel = pd.read_sql_query("SELECT data_planejada, matricula, wo, unidade, horas_planejadas FROM planejamento", engine)
        
    df_apont_rel = pd.read_sql_query("SELECT data_registro, matricula, operador, wo, unidade, horas_normais as horas_realizadas FROM apontamentos WHERE tipo = 'Produção Normal'", engine)
    
    if not df_plan_rel.empty:
        df_plan_rel = df_plan_rel.rename(columns={'data_planejada': 'data_iso'})
        if not df_apont_rel.empty:
            df_apont_rel['data_iso'] = pd.to_datetime(df_apont_rel['data_registro'], format="%d/%m/%Y", errors='coerce').dt.strftime('%Y-%m-%d')
            
            if 'data_fim_gantt' in locals() and data_fim_gantt and 'data_ini_gantt' in locals() and data_ini_gantt:
                df_apont_rel = df_apont_rel[(df_apont_rel['data_iso'] >= data_ini_gantt) & (df_apont_rel['data_iso'] <= data_fim_gantt)]
            elif 'data_ini_gantt' in locals() and data_ini_gantt:
                df_apont_rel = df_apont_rel[df_apont_rel['data_iso'] >= data_ini_gantt]
                
            df_apont_agrup = df_apont_rel.groupby(['data_iso', 'matricula', 'wo', 'unidade'])['horas_realizadas'].sum().reset_index()
        else:
            df_apont_agrup = pd.DataFrame(columns=['data_iso', 'matricula', 'wo', 'unidade', 'horas_realizadas'])
            
        df_aderencia = pd.merge(df_plan_rel, df_apont_agrup, on=['data_iso', 'matricula', 'wo', 'unidade'], how='outer')
        df_aderencia['horas_planejadas'] = df_aderencia['horas_planejadas'].fillna(0)
        df_aderencia['horas_realizadas'] = df_aderencia['horas_realizadas'].fillna(0)
        
        df_colabs_info = pd.read_sql_query("SELECT matricula, nome, linha, data_admissao, data_demissao FROM colaboradores", engine)
        df_active_colabs = df_colabs_info[(df_colabs_info['data_demissao'].isna()) | (df_colabs_info['data_demissao'] == '')]
        
        df_aderencia = pd.merge(df_aderencia, df_active_colabs, on='matricula', how='inner')
        
        if not df_aderencia.empty:
            if 'data_ini_gantt' in locals() and data_ini_gantt and 'data_fim_gantt' in locals() and data_fim_gantt:
                dt_start = pd.to_datetime(data_ini_gantt).date()
                dt_end = pd.to_datetime(data_fim_gantt).date()
            else:
                dt_start = pd.to_datetime(df_aderencia['data_iso'].min()).date()
                dt_end = pd.to_datetime(df_aderencia['data_iso'].max()).date()
            
            date_list = [dt_start + timedelta(days=x) for x in range((dt_end - dt_start).days + 1)]
            
            cursor.execute("SELECT data FROM feriados")
            feriados_bd = [r[0] for r in cursor.fetchall()]
            
            df_ferias_rh = pd.read_sql_query("SELECT matricula, data_inicio, data_fim FROM ferias_colaboradores", engine)
            
            cap_dict = {}
            for _, colab in df_active_colabs.iterrows():
                mat = colab['matricula']
                d_adm = pd.to_datetime(colab['data_admissao'], format='%Y-%m-%d', errors='coerce').date() if pd.notna(colab['data_admissao']) and str(colab['data_admissao']).strip() != '' else date.min
                
                cap_total = 0.0
                for d in date_list:
                    if d < d_adm: continue
                    is_feriado = d.strftime("%Y-%m-%d") in feriados_bd or d.weekday() == 6
                    em_ferias = False
                    filtro_f = df_ferias_rh[df_ferias_rh['matricula'] == mat]
                    for _, vf in filtro_f.iterrows():
                        try:
                            if pd.to_datetime(vf['data_inicio']).date() <= d <= pd.to_datetime(vf['data_fim']).date():
                                em_ferias = True
                                break
                        except: pass
                    if not (is_feriado or em_ferias):
                        c_sq, c_sx, _, _ = obter_parametros_dia(conn, d)
                        if d.weekday() <= 3: cap_total += c_sq
                        elif d.weekday() == 4: cap_total += c_sx
                cap_dict[colab['nome']] = cap_total
            
            df_ad_grafico = df_aderencia.groupby(['linha', 'nome'])[['horas_planejadas', 'horas_realizadas']].sum().reset_index()
            df_ad_grafico = df_ad_grafico.sort_values(by=['linha', 'nome'])
            
            df_ad_grafico['P_Nome'] = df_ad_grafico['nome'].apply(lambda x: str(x).split()[0] if pd.notna(x) else "N/A")
            df_ad_grafico['Exibicao_X'] = "[" + df_ad_grafico['linha'] + "] " + df_ad_grafico['P_Nome']
            df_ad_grafico['capacidade'] = df_ad_grafico['nome'].map(cap_dict).fillna(0)
            
            fig_ad = go.Figure()
            fig_ad.add_trace(go.Bar(x=df_ad_grafico['Exibicao_X'], y=df_ad_grafico['horas_planejadas'], name='Horas Planejadas', marker_color='#ffc107'))
            fig_ad.add_trace(go.Bar(x=df_ad_grafico['Exibicao_X'], y=df_ad_grafico['horas_realizadas'], name='Horas Realizadas', marker_color='#004a99'))
            fig_ad.add_trace(go.Scatter(x=df_ad_grafico['Exibicao_X'], y=df_ad_grafico['capacidade'], name='Capacidade (Teto)', mode='lines+markers', line=dict(color='#28a745', width=3), marker=dict(size=8)))
            
            fig_ad.update_layout(barmode='group', title="Cumprimento de Metas de Carga por Operador Ativo",
                                 xaxis_title="", yaxis_title="Horas Operacionais",
                                 height=380, margin=dict(t=30, b=10),
                                 legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="center", x=0.5))
            st.plotly_chart(fig_ad, width="stretch", key="bar_aderencia_plan_final")
            
            with st.expander("Ver Tabela Detalhada Diária (Aderência)"):
                df_aderencia['Desvio (h)'] = df_aderencia['horas_realizadas'] - df_aderencia['horas_planejadas']
                st.dataframe(df_aderencia[['data_iso', 'nome', 'linha', 'wo', 'unidade', 'horas_planejadas', 'horas_realizadas', 'Desvio (h)']], width="stretch")
        else:
            st.info("Nenhum dado de planejamento ou apontamento para colaboradores ativos neste período.")
    else:
        st.info("Nenhum planejamento registrado para a escala selecionada.")

    st.markdown("---")
    
# ------------------------------------------
# ABA: MATERIAIS E TIMELINE
# ------------------------------------------
elif menu_selecionado == "📦 Materiais e Timeline":
    
    # --- REGRA DE 30 DIAS BLINDADA (Ignora finalizados sem data) ---
    query_so_ativas = """
        SELECT DISTINCT p.so, p.customer 
        FROM projetos p
        LEFT JOIN (
            SELECT wo, MAX(data_fim) as ultima_mov
            FROM kanban_fases
            GROUP BY wo
        ) k ON p.wo = k.wo
        WHERE p.so IS NOT NULL AND TRIM(p.so) != ''
        AND (
            COALESCE(UPPER(TRIM(p.status_producao)), '') != 'FINALIZADO' 
            OR (k.ultima_mov IS NOT NULL AND k.ultima_mov >= CURRENT_DATE - INTERVAL '30 days')
        )
    """
    df_sos_ativas = pd.read_sql_query(query_so_ativas, engine)
    
    opcoes_projetos = []
    if not df_sos_ativas.empty:
        for _, r in df_sos_ativas.iterrows():
            cliente = r['customer'] if pd.notna(r['customer']) else "Sem Cliente"
            opcoes_projetos.append(f"{r['so']} - {cliente}")
    else:
        opcoes_projetos = ["- Nenhum projeto ativo -"]

    tab_faltas, tab_sobras, tab_timeline = st.tabs(["⚠️ Controle de Faltas", "♻️ Apontamento de Sobras", "📈 Linha do Tempo (Timeline)"])

    # ==========================================
    # 1. ABA DE FALTAS DE MATERIAIS
    # ==========================================
    with tab_faltas:
        st.write("Registre os materiais que travam a produção. A data de recebimento formará um marco na linha do tempo do projeto.")
            
        col_mat_esq, col_mat_dir = st.columns([1, 2.5])
            
        with col_mat_esq:
            with st.container(border=True):
                st.markdown("#### ➕ Apontar Nova Falta")
                    
                with st.form("form_novo_material", clear_on_submit=True):
                    projeto_selecionado = st.selectbox("Sales Order (SO) / Cliente*", opcoes_projetos)
                    cod_mat = st.text_input("Código do Material*")
                    desc_mat = st.text_area("Descrição do Material*")
                    qtd_mat = st.number_input("Quantidade*", min_value=1, step=1)
                    dt_prev = st.date_input("Data Prevista de Chegada (Opcional)", value=None, format="DD/MM/YYYY")
                        
                    submit_mat = st.form_submit_button("💾 Registrar Falta", type="primary", use_container_width=True)
                        
                    if submit_mat:
                        if not cod_mat or not desc_mat or qtd_mat <= 0 or projeto_selecionado == "- Nenhum projeto ativo -":
                            st.error("❌ Projeto, Código, Descrição e Quantidade são obrigatórios!")
                        else:
                            so_extraida = projeto_selecionado.split(" - ")[0].strip()
                            dt_prev_str = dt_prev.strftime('%Y-%m-%d') if dt_prev else None
                                
                            cursor.execute("""
                                INSERT INTO kanban_materiais (wo, codigo, descricao, quantidade, data_apontamento, data_prevista_chegada, status)
                                VALUES (%s, %s, %s, %s, CURRENT_TIMESTAMP AT TIME ZONE 'America/Sao_Paulo', %s, 'Faltante')
                            """, (so_extraida, cod_mat.strip(), desc_mat.strip(), qtd_mat, dt_prev_str))
                            conn.commit()
                            st.success("✔️ Material registrado como faltante na SO!")
                            time_sys.sleep(1.5)
                            st.rerun()

        with col_mat_dir:
            st.markdown("#### ⏳ Materiais Aguardando Recebimento")
                
            df_mats = pd.read_sql_query("""
                SELECT m.id, m.wo as so_vinculada, m.codigo, m.descricao, m.quantidade, m.data_prevista_chegada,
                        p.customer as so_customer
                FROM kanban_materiais m
                LEFT JOIN (SELECT DISTINCT so, customer FROM projetos WHERE so IS NOT NULL) p ON m.wo = p.so
                WHERE m.status = 'Faltante'
            """, engine)
                
            if not df_mats.empty:
                sos_faltantes = df_mats['so_vinculada'].unique()
                num_cols_per_row = 3
                    
                for i in range(0, len(sos_faltantes), num_cols_per_row):
                    cols_projetos = st.columns(num_cols_per_row)
                    for j in range(num_cols_per_row):
                        if i + j < len(sos_faltantes):
                            so_falta = sos_faltantes[i + j]
                            df_mats_so = df_mats[df_mats['so_vinculada'] == so_falta]
                                
                            cliente_nome = df_mats_so['so_customer'].iloc[0] if pd.notna(df_mats_so['so_customer'].iloc[0]) else ""
                            if cliente_nome:
                                cliente_abrev = (cliente_nome[:20] + '...') if len(cliente_nome) > 20 else cliente_nome
                                titulo_cabecalho = f"SO: {so_falta}<br><span style='font-size: 11px; font-weight: normal;'>{cliente_abrev}</span>"
                            else:
                                titulo_cabecalho = f"SO: {so_falta}"
                                
                            with cols_projetos[j]:
                                st.markdown(f"<div style='text-align: center; background-color: #f8d7da; color: #721c24; padding: 6px; border-radius: 5px; margin-bottom: 10px; font-weight: bold; border: 1px solid #f5c6cb;'>{titulo_cabecalho}</div>", unsafe_allow_html=True)
                                    
                                for _, row in df_mats_so.iterrows():
                                    with st.container(border=True):
                                        st.markdown(f"**Cód:** `{row['codigo']}`")
                                        st.markdown(f"<span style='font-size: 14px;'>{row['descricao']}</span>", unsafe_allow_html=True)
                                        st.write(f"**Qtd:** {row['quantidade']} un")
                                        prev = pd.to_datetime(row['data_prevista_chegada']).strftime('%d/%m/%Y') if pd.notna(row['data_prevista_chegada']) else "Não informada"
                                        st.caption(f"📅 *Previsão: {prev}*")
                                            
                                        c_b1, c_b2 = st.columns(2)
                                        if c_b1.button("📦 Baixa", key=f"rec_mat_{row['id']}", type="primary", use_container_width=True):
                                            cursor.execute("UPDATE kanban_materiais SET status = 'Recebido', data_recebimento = CURRENT_DATE AT TIME ZONE 'America/Sao_Paulo' WHERE id = %s", (row['id'],))
                                            conn.commit()
                                            st.rerun()
                                                
                                        if c_b2.button("🗑️ Excluir", key=f"del_mat_{row['id']}", use_container_width=True):
                                            cursor.execute("DELETE FROM kanban_materiais WHERE id = %s", (row['id'],))
                                            conn.commit()
                                            st.rerun()
            else:
                st.info("🎉 Nenhum material faltante no momento.")

    # ---------------------------------------------------------
    # SUB-ABA 2: SOBRAS (O Novo Relatório de Controle de Custo)
    # ---------------------------------------------------------
    with tab_sobras:
        st.write("Registre os materiais excedentes durante a montagem para rastreio de custo e reavaliação de engenharia.")
        
        # 1. Adicionado o campo 's.observacao' na Query
        df_sobras = pd.read_sql_query("""
            SELECT s.id, s.so, s.codigo, s.descricao, s.quantidade, s.valor, s.destinacao, s.observacao, s.data_registro,
                    p.customer as so_customer
            FROM materiais_sobra s
            LEFT JOIN (SELECT DISTINCT so, customer FROM projetos WHERE so IS NOT NULL) p ON s.so = p.so
            ORDER BY s.data_registro DESC
        """, engine)
        
        col_sob_esq, col_sob_dir = st.columns([1, 2.5])
        
        with col_sob_esq:
            with st.container(border=True):
                st.markdown("#### ➕ Apontar Sobra")
                
                df_destinacoes = pd.read_sql_query("SELECT destinacao FROM destinacoes_sobra", engine)
                lista_destinacoes = df_destinacoes['destinacao'].tolist() if not df_destinacoes.empty else ["- Cadastre na Manutenção -"]
                
                with st.form("form_nova_sobra", clear_on_submit=True):
                    projeto_sel_sobra = st.selectbox("Sales Order (SO) / Cliente*", opcoes_projetos)
                    cod_sobra = st.text_input("Código do Material*")
                    desc_sobra = st.text_area("Descrição do Material*")
                    
                    c_qtd, c_val = st.columns(2)
                    qtd_sobra = c_qtd.number_input("Quantidade*", min_value=1, step=1)
                    val_sobra = c_val.number_input("Valor Unitário (R$)*", min_value=0.01, step=10.0)
                    
                    dest_sobra = st.selectbox("Destinação / Categoria*", ["- Selecione -"] + lista_destinacoes)
                    
                    # --- ESTE É O CAMPO QUE FALTAVA ---
                    obs_sobra = st.text_area("Motivo Detalhado / Observação*", help="Explique detalhadamente porque sobrou (Erro de separação, Ajuste de BOM, Quebra, etc.)")
                    
                    submit_sobra = st.form_submit_button("💾 Registrar Sobra", type="primary", use_container_width=True)
                    
                    if submit_sobra:
                        # 3. Adicionada a validação do novo campo
                        if not cod_sobra or not desc_sobra or qtd_sobra <= 0 or val_sobra <= 0 or projeto_sel_sobra == "- Nenhum projeto ativo -" or dest_sobra == "- Selecione -" or not obs_sobra.strip():
                            st.error("❌ Preencha todos os campos obrigatórios (incluindo o Motivo Detalhado)!")
                        else:
                            so_ext_sobra = projeto_sel_sobra.split(" - ")[0].strip()
                            
                            # 4. Inserção no banco com a observação
                            cursor.execute("""
                                INSERT INTO materiais_sobra (so, codigo, descricao, quantidade, valor, destinacao, observacao, data_registro)
                                VALUES (%s, %s, %s, %s, %s, %s, %s, CURRENT_TIMESTAMP AT TIME ZONE 'America/Sao_Paulo')
                            """, (so_ext_sobra, cod_sobra.strip(), desc_sobra.strip(), qtd_sobra, val_sobra, dest_sobra, obs_sobra.strip()))
                            conn.commit()
                            st.success("✔️ Sobra de material registrada com sucesso!")
                            time_sys.sleep(1.5)
                            st.rerun()

            st.write("")
            with st.expander("✏️️ Editar ou Excluir Apontamento de Sobra"):
                # 1. Interceta o comando de limpeza e força o reset da primeira caixa
                if st.session_state.get('sucesso_edit_sobra'):
                    st.session_state['so_edit_sobra_sel'] = "- Selecione o Projeto -"
                    st.session_state['sucesso_edit_sobra'] = False
                
                if not df_sobras.empty:
                    df_sos_com_sobra = df_sobras[['so', 'so_customer']].drop_duplicates()
                    lista_sos_edit = ["- Selecione o Projeto -"] + sorted([f"{r['so']} - {r['so_customer'] if pd.notna(r['so_customer']) else 'Sem Cliente'}" for _, r in df_sos_com_sobra.iterrows()])
                    
                    so_edit_sel = st.selectbox("1. Selecione o Projeto (SO):", lista_sos_edit, key="so_edit_sobra_sel")
                    
                    if so_edit_sel != "- Selecione o Projeto -":
                        so_clean_edit = so_edit_sel.split(" - ")[0].strip()
                        df_sobras_filtro = df_sobras[df_sobras['so'] == so_clean_edit]
                        
                        sobra_edit_list = ["- Selecione o Material -"] + [f"ID {r['id']} | Cód: {r['codigo']} - {r['descricao'][:30]}..." for _, r in df_sobras_filtro.iterrows()]
                        sobra_selecionada = st.selectbox("2. Selecione o registro:", sobra_edit_list, key="item_edit_sobra_sel")
                        
                        if sobra_selecionada != "- Selecione o Material -":
                            id_edit = sobra_selecionada.split(" | ")[0].replace("ID ", "")
                            row_sobra = df_sobras_filtro[df_sobras_filtro['id'].astype(str) == id_edit].iloc[0]
                            
                            st.write("**3. Altere os dados abaixo:**")
                            
                            c_e1, c_e2 = st.columns(2)
                            edit_cod = c_e1.text_input("Código do Material", value=row_sobra['codigo'], key="ed_cod_sobra")
                            edit_qtd = c_e2.number_input("Quantidade", value=int(row_sobra['quantidade']), min_value=1, step=1, key="ed_qtd_sobra")
                            
                            edit_desc = st.text_area("Descrição", value=row_sobra['descricao'], key="ed_desc_sobra")
                            
                            df_dest_edit = pd.read_sql_query("SELECT destinacao FROM destinacoes_sobra", engine)
                            list_dest_edit = df_dest_edit['destinacao'].tolist() if not df_dest_edit.empty else ["- Vazio -"]
                            
                            try:
                                idx_dest = list_dest_edit.index(row_sobra['destinacao'])
                            except ValueError:
                                idx_dest = 0
                                
                            c_e3, c_e4 = st.columns(2)
                            edit_val = c_e3.number_input("Valor Unitário (R$)", value=float(row_sobra['valor']), min_value=0.0, step=10.0, key="ed_val_sobra")
                            edit_dest = c_e4.selectbox("Destinação", list_dest_edit, index=idx_dest, key="ed_dest_sobra")
                            
                            # 5. Adicionado o campo de edição da observação
                            obs_atual = row_sobra['observacao'] if 'observacao' in row_sobra and pd.notna(row_sobra['observacao']) else ""
                            edit_obs = st.text_area("Motivo Detalhado / Observação", value=obs_atual, key="ed_obs_sobra")
                            
                            st.write("")
                            c_btn_e1, c_btn_e2 = st.columns([1, 1])
                            
                            if c_btn_e1.button("💾 Salvar Alterações", type="primary", use_container_width=True):
                                if not edit_cod or not edit_desc or not edit_obs.strip():
                                    st.error("Código, Descrição e Observação não podem ficar em branco.")
                                else:
                                    # Grava a alteração da observação no banco
                                    cursor.execute("""
                                        UPDATE materiais_sobra 
                                        SET codigo=%s, descricao=%s, quantidade=%s, valor=%s, destinacao=%s, observacao=%s 
                                        WHERE id=%s
                                    """, (edit_cod.strip(), edit_desc.strip(), edit_qtd, edit_val, edit_dest, edit_obs.strip(), id_edit))
                                    conn.commit()
                                    st.success("✔️ Registro atualizado com sucesso!")
                                    
                                    # Envia o sinal para limpar as caixas na próxima volta
                                    st.session_state['sucesso_edit_sobra'] = True
                                    
                                    time_sys.sleep(1.5)
                                    st.rerun()
                                    
                            if c_btn_e2.button("🗑️ Excluir Registro", use_container_width=True):
                                cursor.execute("DELETE FROM materiais_sobra WHERE id=%s", (id_edit,))
                                conn.commit()
                                st.success("✔️ Registro excluído!")
                                
                                # Envia o sinal para limpar as caixas na próxima volta
                                st.session_state['sucesso_edit_sobra'] = True
                                
                                time_sys.sleep(1.5)
                                st.rerun()
                else:
                    st.info("Nenhuma sobra para editar.")

        with col_sob_dir:
            st.markdown("#### 📊 Extrato de Sobras (Custos e Destinação)")
            
            if not df_sobras.empty:
                # 1. PREPARAÇÃO E CÁLCULO DO VALOR TOTAL
                df_sobras['valor_unit_num'] = pd.to_numeric(df_sobras['valor'], errors='coerce').fillna(0)
                df_sobras['quantidade_num'] = pd.to_numeric(df_sobras['quantidade'], errors='coerce').fillna(0)
                df_sobras['valor_total_calc'] = df_sobras['quantidade_num'] * df_sobras['valor_unit_num']
                df_sobras['mes_ano'] = pd.to_datetime(df_sobras['data_registro']).dt.strftime('%m/%Y')
                
                # 2. FILTROS INTERATIVOS DE TELA
                meses_disp = ["- Todos os Meses -"] + sorted(df_sobras['mes_ano'].unique().tolist(), reverse=True)
                projetos_disp = ["- Todos os Projetos -"] + sorted(df_sobras['so'].unique().tolist())
                
                cf1, cf2 = st.columns(2)
                filtro_mes = cf1.selectbox("📅 Filtrar por Mês:", meses_disp, key="filtro_mes_sobra_geral")
                filtro_proj = cf2.selectbox("📁 Filtrar por Projeto:", projetos_disp, key="filtro_proj_sobra_geral")
                
                # Aplica os filtros na tabela e gráficos
                df_sobras_filt = df_sobras.copy()
                if filtro_mes != "- Todos os Meses -":
                    df_sobras_filt = df_sobras_filt[df_sobras_filt['mes_ano'] == filtro_mes]
                if filtro_proj != "- Todos os Projetos -":
                    df_sobras_filt = df_sobras_filt[df_sobras_filt['so'] == filtro_proj]

                if not df_sobras_filt.empty:
                    # --- GRÁFICOS ATUALIZADOS ---
                    cg1, cg2 = st.columns(2)
                    
                    with cg1:
                        df_graf_so = df_sobras_filt.groupby('so')['valor_total_calc'].sum().reset_index()
                        df_graf_so = df_graf_so.sort_values(by='valor_total_calc', ascending=True).tail(10)
                        df_graf_so['valor_str'] = df_graf_so['valor_total_calc'].apply(lambda x: f"R$ {x:,.2f}".replace(",", "X").replace(".", ",").replace("X", "."))
                        
                        fig_so = px.bar(df_graf_so, x='valor_total_calc', y='so', orientation='h', 
                                        title="Top 10 Projetos (Custo Total R$)",
                                        text='valor_str',
                                        color_discrete_sequence=['#dc3545'])
                        
                        fig_so.update_traces(textposition='auto', textfont=dict(color='white' if len(df_graf_so) > 0 else 'black'))
                        fig_so.update_layout(height=280, margin=dict(l=10, r=20, t=30, b=10), xaxis=dict(showticklabels=False, title=""), yaxis=dict(title=""))
                        st.plotly_chart(fig_so, use_container_width=True)
                        
                    with cg2:
                        df_graf_dest = df_sobras_filt.groupby('destinacao')['valor_total_calc'].sum().reset_index()
                        
                        fig_dest = px.pie(df_graf_dest, names='destinacao', values='valor_total_calc', hole=0.45, 
                                            title="Proporção Financeira por Destinação",
                                            color_discrete_sequence=px.colors.qualitative.Pastel)
                        
                        fig_dest.update_traces(textinfo='percent', textposition='inside', insidetextorientation='radial')
                        fig_dest.update_layout(height=280, margin=dict(l=10, r=10, t=30, b=10), 
                                                legend=dict(orientation="h", yanchor="top", y=-0.1, xanchor="center", x=0.5))
                        st.plotly_chart(fig_dest, use_container_width=True)
                    
                    st.markdown("<hr style='margin-top: 5px; margin-bottom: 15px;'>", unsafe_allow_html=True)
                    
                    # --- TABELA CORRIGIDA (Unitário e Total) ---
                    df_sobras_view = df_sobras_filt.copy()
                    df_sobras_view['data_registro'] = pd.to_datetime(df_sobras_view['data_registro']).dt.strftime('%d/%m/%Y')
                    
                    df_sobras_view['v_unit_str'] = df_sobras_view['valor_unit_num'].apply(lambda x: f"R$ {float(x):,.2f}".replace(",", "X").replace(".", ",").replace("X", "."))
                    df_sobras_view['v_total_str'] = df_sobras_view['valor_total_calc'].apply(lambda x: f"R$ {float(x):,.2f}".replace(",", "X").replace(".", ",").replace("X", "."))
                    
                    cols_rename = {
                        'so': 'SO', 'so_customer': 'Cliente', 'codigo': 'Código', 'descricao': 'Descrição',
                        'quantidade': 'Qtd', 'v_unit_str': 'V. Unitário', 'v_total_str': 'Custo Total', 
                        'destinacao': 'Destinação', 'observacao': 'Motivo Detalhado', 'data_registro': 'Data'
                    }
                    
                    st.dataframe(df_sobras_view[['so', 'so_customer', 'codigo', 'descricao', 'quantidade', 'v_unit_str', 'v_total_str', 'destinacao', 'observacao', 'data_registro']].rename(columns=cols_rename), width="stretch", hide_index=True)
                else:
                    st.warning("Nenhum dado encontrado para os filtros aplicados.")
            else:
                st.info("Nenhuma sobra de material registrada até o momento.")

    # ==========================================
    # TIMELINE E MARCOS DO PROJETO (Estilo Infográfico Executivo)
    # ==========================================
    with tab_timeline:
        st.markdown("### 📈 Análise de Ciclo de Vida do Projeto (Timeline Executiva)")
        st.write("Visão consolidada estilo infográfico: todos os eventos, entregas, paradas e materiais dispostos cronologicamente para apresentação gerencial.")
        
        if not df_sos_ativas.empty:
            lista_sos_tl = [f"{r['so']} - {r['customer'] if pd.notna(r['customer']) else ''}" for _, r in df_sos_ativas.iterrows()]
            so_selecionada_str = st.selectbox("🔍 Selecione o Projeto (SO):", ["- Selecione -"] + sorted(lista_sos_tl), key="so_timeline_sel")
            
            if so_selecionada_str != "- Selecione -":
                so_selecionada = so_selecionada_str.split(" - ")[0].strip()
                
                # 1. BUSCA DE DADOS KANBAN (Engenharia e Fábrica)
                df_fases_tl = pd.read_sql_query("""
                    SELECT k.fase, k.responsavel, k.categoria, k.data_inicio, k.data_fim, 
                           COALESCE(k.wo, 'Engenharia') as identificador
                    FROM kanban_fases k
                    LEFT JOIN projetos p ON k.wo = p.wo
                    WHERE k.so = %(so)s OR p.so = %(so)s
                """, engine, params={"so": so_selecionada})
                
                # 2. BUSCA DE APONTAMENTOS REAIS (Retrabalhos e Paradas)
                df_apont_tl = pd.read_sql_query("""
                    SELECT atividade as fase, operador as responsavel, tipo as categoria, 
                           data_registro, hora_inicio
                    FROM apontamentos
                    WHERE so = %(so)s AND tipo IN ('Retrabalho', 'Parada')
                """, engine, params={"so": so_selecionada})
                
                # 3. BUSCA DE MATERIAL (Marcos Logísticos)
                df_mats_tl = pd.read_sql_query("""
                    SELECT codigo, data_recebimento 
                    FROM kanban_materiais 
                    WHERE wo = %(so)s AND status = 'Recebido'
                """, engine, params={"so": so_selecionada})
                
                # --- MONTAGEM DO CONJUNTO DE EVENTOS PARA O INFOGRÁFICO ---
                eventos = []

                # Eventos do Kanban (Cria 1 ponto pro Início e 1 ponto pro Fim)
                if not df_fases_tl.empty:
                    for _, r in df_fases_tl.iterrows():
                        if pd.notna(r['data_inicio']):
                            eventos.append({
                                'Data': pd.to_datetime(r['data_inicio']),
                                'Nome': f"Início: {r['fase']}",
                                'Categoria': r['categoria'],
                                'Detalhe': f"Resp: {r['responsavel']} | Ref: {r['identificador']}",
                                'Icone': '⚙️' if r['categoria'] == 'Engenharia' else '🏭'
                            })
                        if pd.notna(r['data_fim']):
                            eventos.append({
                                'Data': pd.to_datetime(r['data_fim']),
                                'Nome': f"Conclusão: {r['fase']}",
                                'Categoria': r['categoria'],
                                'Detalhe': f"Resp: {r['responsavel']} | Ref: {r['identificador']}",
                                'Icone': '✅'
                            })

                # Eventos de Perdas (Retrabalho e Parada)
                if not df_apont_tl.empty:
                    def converter_datahora(d_str, h_str):
                        try:
                            if len(h_str.split(':')) == 2: h_str += ':00'
                            return pd.to_datetime(f"{d_str} {h_str}", format="%d/%m/%Y %H:%M:%S")
                        except: return pd.NaT

                    df_apont_tl['data_inicio'] = df_apont_tl.apply(lambda r: converter_datahora(r['data_registro'], r['hora_inicio']), axis=1)
                    for _, r in df_apont_tl.dropna(subset=['data_inicio']).iterrows():
                        eventos.append({
                            'Data': r['data_inicio'],
                            'Nome': f"{r['categoria']}: {r['fase'][:15]}...",
                            'Categoria': r['categoria'],
                            'Detalhe': f"Op: {r['responsavel']}",
                            'Icone': '⚠️' if r['categoria'] == 'Retrabalho' else '🛑'
                        })

                # Eventos Logísticos
                if not df_mats_tl.empty:
                    for _, r in df_mats_tl.iterrows():
                        if pd.notna(r['data_recebimento']):
                            eventos.append({
                                'Data': pd.to_datetime(r['data_recebimento']),
                                'Nome': f"Material Rec.",
                                'Categoria': 'Logística',
                                'Detalhe': f"Código: {r['codigo']}",
                                'Icone': '📦'
                            })

                if eventos:
                    df_ev = pd.DataFrame(eventos)
                    df_ev = df_ev.sort_values('Data').reset_index(drop=True)
                    df_ev['Data_Str'] = df_ev['Data'].dt.strftime('%d/%m/%Y %H:%M')

                    # --- CONSTRUÇÃO DO GRÁFICO (Estilo Lollipop / Pin) ---
                    fig_tl = go.Figure()

                    # 1. Linha Base Central (Eixo X visível)
                    data_min = df_ev['Data'].min() - pd.Timedelta(days=1)
                    data_max = df_ev['Data'].max() + pd.Timedelta(days=1)
                    
                    fig_tl.add_trace(go.Scatter(
                        x=[data_min, data_max], y=[0, 0],
                        mode="lines", line=dict(color="#ced4da", width=5),
                        hoverinfo="skip", showlegend=False
                    ))

                    # 2. Definição de Cores e Alturas (Staggering para não encavalar)
                    cores_map = {
                        "Engenharia": "#004a99", # Azul Escuro
                        "Fábrica": "#28a745",    # Verde
                        "Retrabalho": "#dc3545", # Vermelho
                        "Parada": "#ffc107",     # Amarelo
                        "Logística": "#17a2b8"   # Ciano
                    }
                    
                    # Alturas alternadas para os balões de texto (+ e - afastam da linha central)
                    y_levels = [1, -1, 1.5, -1.5, 0.6, -0.6, 2, -2, 1.2, -1.2]

                    # 3. Desenhando cada evento (Haste + Círculo + Texto)
                    for i, row in df_ev.iterrows():
                        y_pos = y_levels[i % len(y_levels)]
                        cor = cores_map.get(row['Categoria'], "#6c757d")

                        # Haste (linha vertical fina)
                        fig_tl.add_trace(go.Scatter(
                            x=[row['Data'], row['Data']], y=[0, y_pos],
                            mode="lines", line=dict(color=cor, width=2),
                            hoverinfo="skip", showlegend=False
                        ))

                        # Círculo com o Ícone (O Pin)
                        fig_tl.add_trace(go.Scatter(
                            x=[row['Data']], y=[y_pos],
                            mode="markers+text",
                            marker=dict(size=32, color="white", line=dict(color=cor, width=3.5)),
                            text=row['Icone'],
                            textfont=dict(size=16),
                            textposition="middle center",
                            hoverinfo="text",
                            hovertext=f"<b>{row['Data_Str']}</b><br>{row['Categoria']}<br><i>{row['Nome']}</i><br>{row['Detalhe']}",
                            showlegend=False
                        ))

                        # Texto Descritivo flutuando acima ou abaixo do Pin
                        offset = 0.35 if y_pos > 0 else -0.35
                        fig_tl.add_annotation(
                            x=row['Data'], y=y_pos + offset,
                            text=f"<b>{row['Nome']}</b><br><span style='font-size:11px;color:gray'>{row['Data_Str'][:10]}</span>",
                            showarrow=False,
                            font=dict(size=12, color="#333"),
                            align="center"
                        )

                    # 4. Adicionando botões de legenda simulados
                    for cat, cor in cores_map.items():
                        if cat in df_ev['Categoria'].values:
                            fig_tl.add_trace(go.Scatter(
                                x=[None], y=[None], mode="markers",
                                marker=dict(size=12, color=cor),
                                name=cat
                            ))

                    # 5. Layout e Acabamento Final
                    fig_tl.update_layout(
                        height=600,
                        plot_bgcolor='white',
                        margin=dict(t=30, b=50, l=20, r=20),
                        xaxis=dict(showgrid=True, gridcolor='#f8f9fa', showline=False, zeroline=False, tickformat="%d/%m\n%Y"),
                        yaxis=dict(showgrid=False, showticklabels=False, zeroline=False, range=[-3, 3]),
                        legend=dict(orientation="h", yanchor="top", y=-0.1, xanchor="center", x=0.5, title="")
                    )

                    st.plotly_chart(fig_tl, use_container_width=True)
                    
                    with st.expander("Ver Log Tabela de Eventos"):
                        st.dataframe(df_ev[['Data_Str', 'Categoria', 'Nome', 'Detalhe']].rename(columns={'Data_Str': 'Data'}), use_container_width=True)
                else:
                    st.info("O projeto selecionado não possui eventos registrados (Kanban, Perdas ou Material).")
        else:
            st.info("Nenhuma Ordem de Venda (SO) ativa ou finalizada recentemente encontrada.")

# ------------------------------------------
# ABA: MANUTENÇÃO E IMPORTAÇÃO
# ------------------------------------------
elif menu_selecionado == "🔍 Manutenção":
    if user_role == "viewer":
        st.error("🔒 Acesso Restrito - Modo de Visualização Gerencial (Apenas Leitura)")
    else:
        st.subheader("⚙️ Manutenção de Dados Mestre")
        
        cat_manut = st.radio("Selecione a Tabela de Visualização/Edição:", [
            "Colaboradores", "Férias", "Feriados", 
            "Calendário Lucy", "Configurações (Erros e Paradas)", "Parâmetros de Jornada", 
            "Responsáveis (Projetos)", "Destinações de Sobra", 
            "Parâmetros de Custo (HH/OH)", "Itens Kanban", "Fáscias (Itens Ignorados)", "Motivos de Auditoria", # <--- AQUI
            "Categorias de Produto",
            "📥 Importação de Excel (Em Lote)"
        ], horizontal=True)
        
        with st.container(border=True):
            if cat_manut == "📥 Importação de Excel (Em Lote)":
                st.subheader("📤 Importação via Excel")
                
                # ADICIONADO: "Itens Kanban" e "Fáscias" na lista de opções
                op_c = st.selectbox("Qual tabela deseja atualizar via Excel?", [
                    "WOs/SOs", "Colaboradores", "Férias", "Calendário Lucy", 
                    "Feriados", "Tipos de Erro", "Causadores de Erro", 
                    "Itens Kanban", "Fáscias (Itens Ignorados)"
                ])
                
                guias = {
                    "WOs/SOs": ["so", "customer", "wo", "item", "product_name", "qtde", "horas_vendidas", "linha"],
                    "Colaboradores": ["matricula", "nome", "linha", "data_admissao", "data_demissao"],
                    "Férias": ["matricula", "data_inicio", "data_fim"],
                    "Calendário Lucy": ["start_date", "end_date", "std_month", "lucy_month", "week"],
                    "Feriados": ["data", "descricao"],
                    "Tipos de Erro": ["erro"],
                    "Causadores de Erro": ["causador"],
                    "Itens Kanban": ["codigo", "descricao"],             # <--- NOVA GUIA (Planilha A)
                    "Fáscias (Itens Ignorados)": ["codigo", "descricao", "motivo"] # <--- NOVA GUIA (Planilha B)
                }
                
                colunas_de_data = {
                    "Colaboradores": ["data_admissao", "data_demissao"],
                    "Férias": ["data_inicio", "data_fim"],
                    "Calendário Lucy": ["start_date", "end_date"],
                    "Feriados": ["data"]
                }
                
                st.markdown(f"""
                <div style="background-color: #e8f0fe; padding: 15px; border-radius: 10px; border-left: 5px solid #004a99; margin-bottom: 20px;">
                    <p style="margin:0;"><b>Colunas Requeridas no Excel (1ª Linha):</b><br>
                    <code>{" | ".join(guias[op_c])}</code></p>
                </div>
                """, unsafe_allow_html=True)
                
                f_xlsx = st.file_uploader("Selecione a Planilha (.xlsx)", type=["xlsx"])
                if f_xlsx and st.button("🚀 EXECUTAR IMPORTAÇÃO", width="stretch"):
                    try:
                        df_up = pd.read_excel(f_xlsx)
                        
                        # 1. Força os nomes das colunas pela ordem esperada no ecrã (Como sempre foi)
                        df_up.columns = guias[op_c]
                        
                        # 2. Formata as datas para o padrão do banco
                        if op_c in colunas_de_data:
                            df_up = formatar_datas_para_banco(df_up, colunas_de_data[op_c])
                        
                        # 3. Tesoura de Segurança (Isto resolve o erro ao importar com o banco vazio!)
                        # Remove as linhas fantasmas/vazias que o Excel cria no final do arquivo
                        if op_c == "Calendário Lucy":
                            df_up = df_up.dropna(subset=['week'])
                            df_up = df_up[df_up['week'].astype(str).str.strip() != '']
                            df_up = df_up.drop_duplicates(subset=['week'])
                            
                        elif op_c in ["Itens Kanban", "Fáscias (Itens Ignorados)"]:
                            df_up = df_up.dropna(subset=['codigo'])
                            df_up = df_up[df_up['codigo'].astype(str).str.strip() != '']
                            df_up = df_up.drop_duplicates(subset=['codigo'])
                        
                        target = {
                            "WOs/SOs": ("projetos", True), "Colaboradores": ("colaboradores", False), 
                            "Férias": ("ferias_colaboradores", False), "Calendário Lucy": ("calendario_lucy", False),
                            "Feriados": ("feriados", False), "Tipos de Erro": ("tipos_erro", False),
                            "Causadores de Erro": ("causadores_erro", False),
                            "Itens Kanban": ("itens_kanban", False),                       
                            "Fáscias (Itens Ignorados)": ("itens_ignorados_auditoria", False) 
                        }
                        
                        t_name, has_status = target[op_c]
                        if has_status: df_up['status_producao'] = 'Não iniciada'
                        if op_c == "WOs/SOs": df_up['item'] = ""
                        
                        # 4. Grava no banco de dados
                        df_up.to_sql(t_name, engine, if_exists='append', index=False)
                        st.success(f"✔️ Carga de '{op_c}' concluída com sucesso no banco de dados!")
                        
                    except Exception as e:
                        if "UniqueViolation" in str(e) or "duplicate key" in str(e).lower():
                            st.error("❌ Erro: Você tentou importar códigos que JÁ ESTÃO cadastrados no banco de dados. O sistema bloqueou para evitar duplicatas.")
                        else:
                            st.error(f"❌ Erro na importação. Verifique se as colunas estão corretas. Detalhe técnico: {e}")

            elif cat_manut == "Parâmetros de Jornada":
                st.write("**Histórico de Vigências de Jornada**")
                df_param = pd.read_sql_query("SELECT * FROM parametros_jornada ORDER BY data_inicio DESC", engine)
                df_param = padronizar_datas_para_tela(df_param, ['data_inicio', 'data_fim'])
                st.dataframe(df_param, width="stretch")
                
                st.markdown("---")
                st.write("**Cadastrar Nova Regra de Jornada**")
                st.caption("Atenção: Ao cadastrar uma nova regra, a anterior será encerrada um dia antes da data de início selecionada.")
                with st.form("form_nova_jornada"):
                    c1, c2, c3 = st.columns(3)
                    d_ini_n = c1.date_input("Válido a partir de (Início da Nova Regra):", date.today() + timedelta(days=1), format="DD/MM/YYYY")
                    h_sq_n = c2.time_input("Hora de Saída (Seg-Qui)", time(17,5))
                    c_sq_n = c2.number_input("Carga Horária-Relógio (Seg-Qui)", value=8.17, step=0.01)
                    h_sx_n = c3.time_input("Hora de Saída (Sexta)", time(15,0))
                    c_sx_n = c3.number_input("Carga Horária-Relógio (Sexta)", value=6.25, step=0.01)
                    
                    if st.form_submit_button("💾 Aplicar e Salvar Nova Vigência"):
                        data_iso_nova = d_ini_n.strftime("%Y-%m-%d")
                        cursor.execute("UPDATE parametros_jornada SET data_fim = TO_CHAR(%s::DATE - INTERVAL '1 day', 'YYYY-MM-DD') WHERE data_fim IS NULL", (data_iso_nova,))
                        cursor.execute("INSERT INTO parametros_jornada (data_inicio, carga_seg_qui, carga_sexta, hora_saida_seg_qui, hora_saida_sexta) VALUES (%s,%s,%s,%s,%s)", 
                                       (data_iso_nova, c_sq_n, c_sx_n, h_sq_n.strftime("%H:%M"), h_sx_n.strftime("%H:%M")))
                        conn.commit()
                        st.success("✔️ Nova regra de jornada e horário de saída aplicada com sucesso!")
                        st.rerun()

            elif cat_manut == "Colaboradores":
                c_col1, c_col2 = st.columns([1, 2])
                with c_col1:
                    with st.expander("➕ Cadastrar Novo Colaborador", expanded=True):
                        with st.form("form_novo_colab", clear_on_submit=True):
                            mat_n = st.text_input("Matrícula (Pode ser alfanumérico):*")
                            nome_n = st.text_input("Nome Completo:*")
                            
                            df_linhas_existentes = pd.read_sql_query("SELECT DISTINCT linha FROM colaboradores WHERE linha IS NOT NULL AND linha != ''", engine)
                            linhas_lista = df_linhas_existentes['linha'].tolist()
                            linha_n = st.selectbox("Setor / Linha:*", ["- Digitar Novo Setor -"] + linhas_lista)
                            nova_linha_n = st.text_input("Digite o Novo Setor (Se selecionou a primeira opção):")
                            
                            dt_adm = st.date_input("Data de Admissão:*", format="DD/MM/YYYY")
                            
                            if st.form_submit_button("💾 Salvar Colaborador", type="primary", use_container_width=True):
                                linha_final = nova_linha_n.strip() if linha_n == "- Digitar Novo Setor -" else linha_n
                                
                                if not mat_n or not nome_n or not linha_final:
                                    st.error("Preencha Matrícula, Nome e Setor.")
                                else:
                                    try:
                                        cursor.execute("INSERT INTO colaboradores (matricula, nome, linha, data_admissao, data_demissao) VALUES (%s, %s, %s, %s, NULL)", 
                                                       (mat_n.strip(), nome_n.strip().upper(), linha_final, dt_adm.strftime("%Y-%m-%d")))
                                        conn.commit()
                                        st.success(f"✔️ {nome_n} cadastrado com sucesso!")
                                        time_sys.sleep(1.5)
                                        st.rerun()
                                    except Exception as e:
                                        conn.rollback()
                                        if "UniqueViolation" in str(e) or "duplicate key" in str(e).lower():
                                            st.error("❌ Esta matrícula já existe no sistema.")
                                        else:
                                            st.error(f"❌ Erro ao salvar: {e}")
                                            
                    with st.expander("🔻 Registrar Desligamento", expanded=False):
                        colab_ativos = pd.read_sql_query("SELECT matricula, nome FROM colaboradores WHERE data_demissao IS NULL OR data_demissao = ''", engine)
                        if not colab_ativos.empty:
                            mat_dem = st.selectbox("Selecione o Colaborador:", [f"{r['matricula']} - {r['nome']}" for _, r in colab_ativos.iterrows()])
                            d_dem = st.date_input("Data de Desligamento", date.today(), format="DD/MM/YYYY")
                            if st.button("💾 Registrar Desligamento", use_container_width=True):
                                cursor.execute("UPDATE colaboradores SET data_demissao = %s WHERE matricula = %s", (d_dem.strftime("%Y-%m-%d"), mat_dem.split(" - ")[0]))
                                conn.commit()
                                st.success("✔️ Desligamento registrado!")
                                time_sys.sleep(1.5)
                                st.rerun()
                        else:
                            st.info("Não há colaboradores ativos para desligar.")
                            
                with c_col2:
                    st.write("**Lista Geral de Colaboradores**")
                    df_colab_view = pd.read_sql_query("SELECT matricula, nome, linha, data_admissao, data_demissao FROM colaboradores ORDER BY nome", engine)
                    df_colab_view = padronizar_datas_para_tela(df_colab_view, ['data_admissao', 'data_demissao'])
                    st.dataframe(df_colab_view, width="stretch", hide_index=True)

            elif cat_manut == "Responsáveis (Projetos)":
                st.write("**Cadastrar Novo Responsável / Equipe**")
                with st.form("form_resp"):
                    c_r1, c_r2 = st.columns(2)
                    n_resp = c_r1.text_input("Nome do Responsável ou Equipe:")
                    n_setor = c_r2.text_input("Setor / Especialidade (Ex: Engenharia Elétrica):")
                    
                    if st.form_submit_button("💾 Salvar Responsável"):
                        if n_resp and n_setor:
                            cursor.execute("INSERT INTO projetistas (nome, especialidade) VALUES (%s, %s)", (n_resp, n_setor))
                            conn.commit()
                            st.success("Responsável cadastrado!")
                            st.rerun()
                        else:
                            st.error("Preencha o Nome e o Setor.")
                            
                st.write("**Lista de Responsáveis Atuais**")
                df_proj_view = pd.read_sql_query("SELECT id, nome as \"Responsável\", especialidade as \"Setor\" FROM projetistas ORDER BY nome", engine)
                st.dataframe(df_proj_view, width="stretch", hide_index=True)
            
            elif cat_manut == "Férias":
                c_f1, c_f2 = st.columns([1, 2])
                with c_f1:
                    st.write("**Lançar Férias**")
                    colab_df = pd.read_sql_query("SELECT matricula, nome FROM colaboradores WHERE data_demissao IS NULL OR data_demissao = ''", engine)
                    mat_f = st.selectbox("Colaborador:", [f"{r['matricula']} - {r['nome']}" for _, r in colab_df.iterrows()])
                    d_ini = st.date_input("Data de Início", date.today(), format="DD/MM/YYYY")
                    d_fim = st.date_input("Data de Fim", date.today() + timedelta(days=30), format="DD/MM/YYYY")
                    if st.button("💾 Salvar Período", width="stretch"):
                        cursor.execute("INSERT INTO ferias_colaboradores (matricula, data_inicio, data_fim) VALUES (%s,%s,%s)", (mat_f.split(" - ")[0], d_ini.strftime("%Y-%m-%d"), d_fim.strftime("%Y-%m-%d")))
                        conn.commit(); st.success("Férias registradas!"); st.rerun()
                with c_f2:
                    st.write("**Períodos Cadastrados**")
                    df_ferias_view = pd.read_sql_query("SELECT * FROM ferias_colaboradores", engine)
                    df_ferias_view = padronizar_datas_para_tela(df_ferias_view, ['data_inicio', 'data_fim'])
                    st.dataframe(df_ferias_view, width="stretch")
                    
            elif cat_manut == "Feriados":
                df_feriados_view = pd.read_sql_query("SELECT * FROM feriados", engine)
                df_feriados_view = padronizar_datas_para_tela(df_feriados_view, ['data'])
                st.dataframe(df_feriados_view, width="stretch")
                
            elif cat_manut == "Calendário Lucy":
                df_cal_view = pd.read_sql_query("SELECT * FROM calendario_lucy", engine)
                df_cal_view = padronizar_datas_para_tela(df_cal_view, ['start_date', 'end_date'])
                st.dataframe(df_cal_view, width="stretch")
                
            elif cat_manut == "Configurações (Erros e Paradas)":
                cf1, cf2, cf3 = st.columns(3)
                with cf1:
                    st.write("**Categorias de Parada**")
                    add_p = st.text_input("Nova Parada:")
                    if st.button("Salvar Parada", width="stretch") and add_p:
                        cursor.execute("INSERT INTO categorias_parada (categoria) VALUES (%s) ON CONFLICT (categoria) DO NOTHING", (add_p,))
                        conn.commit(); st.rerun()
                    st.dataframe(pd.read_sql_query("SELECT * FROM categorias_parada", engine), width="stretch")
                with cf2:
                    st.write("**Tipos de Erro**")
                    add_e = st.text_input("Novo Erro:")
                    if st.button("Salvar Erro", width="stretch") and add_e:
                        cursor.execute("INSERT INTO tipos_erro (erro) VALUES (%s) ON CONFLICT (erro) DO NOTHING", (add_e,))
                        conn.commit(); st.rerun()
                    st.dataframe(pd.read_sql_query("SELECT * FROM tipos_erro", engine), width="stretch")
                with cf3:
                    st.write("**Causadores**")
                    add_c = st.text_input("Novo Causador:")
                    if st.button("Salvar Causador", width="stretch") and add_c:
                        cursor.execute("INSERT INTO causadores_erro (causador) VALUES (%s) ON CONFLICT (causador) DO NOTHING", (add_c,))
                        conn.commit(); st.rerun()
                    st.dataframe(pd.read_sql_query("SELECT * FROM causadores_erro", engine), width="stretch")

            elif cat_manut == "Destinações de Sobra":
                st.write("**Justificativas / Destinações para Sobra de Material**")
                add_d = st.text_input("Nova Destinação:")
                if st.button("Salvar Destinação", width="stretch") and add_d:
                    cursor.execute("INSERT INTO destinacoes_sobra (destinacao) VALUES (%s) ON CONFLICT (destinacao) DO NOTHING", (add_d,))
                    conn.commit(); st.rerun()
                st.dataframe(pd.read_sql_query("SELECT destinacao as \"Destinação\" FROM destinacoes_sobra", engine), width="stretch", hide_index=True)

            # --- 1. GESTÃO DE TAXAS GLOBAIS ---
            elif cat_manut == "Parâmetros de Custo (HH/OH)":
                st.write("**Atualização de Taxas Financeiras para Auditoria**")
                
                # Lê do banco para preencher o formulário
                df_params = pd.read_sql_query("SELECT parametro, valor FROM parametros_custos", engine)
                dict_p = dict(zip(df_params['parametro'], df_params['valor']))
                
                with st.form("form_params"):
                    c1, c2 = st.columns(2)
                    v_hh = c1.number_input("Taxa HH (Divisor)", value=float(dict_p.get('taxa_hh', 77.17)), step=1.0)
                    v_oh = c2.number_input("Taxa OH (Multiplicador)", value=float(dict_p.get('taxa_oh', 1.7569)), step=0.1)
                    
                    if st.form_submit_button("💾 Salvar Novas Taxas", type="primary"):
                        cursor.execute("UPDATE parametros_custos SET valor = %s WHERE parametro = 'taxa_hh'", (v_hh,))
                        cursor.execute("UPDATE parametros_custos SET valor = %s WHERE parametro = 'taxa_oh'", (v_oh,))
                        conn.commit()
                        st.success("Taxas atualizadas no banco de dados!")
                        st.rerun()

            # --- 2. GESTÃO DE ITENS KANBAN ---
            elif cat_manut == "Itens Kanban":
                st.write("**Cadastro de Códigos Tratados via Kanban (Serão ignorados como Furo/Falta)**")
                with st.form("form_kbn", clear_on_submit=True):
                    c1, c2 = st.columns([1, 2])
                    cod = c1.text_input("Código do Item*")
                    desc = c2.text_input("Descrição")
                    
                    if st.form_submit_button("➕ Adicionar Item", type="primary"):
                        if cod:
                            cursor.execute("INSERT INTO itens_kanban (codigo, descricao) VALUES (%s, %s) ON CONFLICT (codigo) DO NOTHING", (cod.strip(), desc.strip()))
                            conn.commit()
                            st.success(f"Item {cod} adicionado!")
                            st.rerun()
                            
                st.write("**Itens Cadastrados:**")
                df_kbn = pd.read_sql_query("SELECT codigo as \"Código\", descricao as \"Descrição\" FROM itens_kanban ORDER BY codigo", engine)
                st.dataframe(df_kbn, width="stretch", hide_index=True)
                
                with st.expander("🗑️ Excluir Item Kanban"):
                    del_kbn = st.selectbox("Selecione para excluir:", ["- Selecione -"] + df_kbn['Código'].tolist() if not df_kbn.empty else ["- Vazio -"])
                    if st.button("Confirmar Exclusão") and del_kbn != "- Selecione -":
                        cursor.execute("DELETE FROM itens_kanban WHERE codigo = %s", (del_kbn,))
                        conn.commit(); st.rerun()

            # --- GESTÃO DE MOTIVOS DE AUDITORIA ---
            elif cat_manut == "Motivos de Auditoria":
                st.write("**Cadastro de Causas Raízes para Divergências (3-Way Match)**")
                with st.form("form_motivos_auditoria", clear_on_submit=True):
                    add_m = st.text_input("Novo Motivo/Justificativa:")
                    if st.form_submit_button("➕ Salvar Motivo", type="primary"):
                        if add_m:
                            cursor.execute("INSERT INTO motivos_auditoria (motivo) VALUES (%s) ON CONFLICT (motivo) DO NOTHING", (add_m.strip(),))
                            conn.commit()
                            st.success("✔️ Motivo cadastrado!")
                            st.rerun()
                            
                df_motivos = pd.read_sql_query("SELECT motivo as \"Motivos Cadastrados\" FROM motivos_auditoria ORDER BY motivo", engine)
                st.dataframe(df_motivos, width="stretch", hide_index=True)
                
                with st.expander("🗑️ Excluir Motivo"):
                    del_m = st.selectbox("Selecione o motivo para excluir:", ["- Selecione -"] + df_motivos['Motivos Cadastrados'].tolist() if not df_motivos.empty else ["- Vazio -"])
                    if st.button("Confirmar Exclusão") and del_m != "- Selecione -":
                        cursor.execute("DELETE FROM motivos_auditoria WHERE motivo = %s", (del_m,))
                        conn.commit(); st.rerun()

            # --- 3. GESTÃO DE FÁSCIAS / IGNORADOS ---
            elif cat_manut == "Fáscias (Itens Ignorados)":
                st.write("**Cadastro de Matérias-Primas consumidas em WOs externas (Excluídas totalmente da Auditoria)**")
                with st.form("form_fasc", clear_on_submit=True):
                    c1, c2, c3 = st.columns([1, 2, 2])
                    cod = c1.text_input("Código da Chapa/Item*")
                    desc = c2.text_input("Descrição")
                    motivo = c3.text_input("Justificativa", value="Fáscia - Consumo em WO Externa")
                    
                    if st.form_submit_button("➕ Adicionar Exceção", type="primary"):
                        if cod:
                            cursor.execute("INSERT INTO itens_ignorados_auditoria (codigo, descricao, motivo) VALUES (%s, %s, %s) ON CONFLICT (codigo) DO NOTHING", (cod.strip(), desc.strip(), motivo.strip()))
                            conn.commit()
                            st.success("Exceção adicionada com sucesso!")
                            st.rerun()
                            
                st.write("**Exceções Cadastradas:**")
                df_fasc = pd.read_sql_query("SELECT codigo as \"Código\", descricao as \"Descrição\", motivo as \"Motivo\" FROM itens_ignorados_auditoria ORDER BY codigo", engine)
                st.dataframe(df_fasc, width="stretch", hide_index=True)
                
                with st.expander("🗑️ Remover Exceção"):
                    del_fasc = st.selectbox("Selecione o código para voltar a auditar:", ["- Selecione -"] + df_fasc['Código'].tolist() if not df_fasc.empty else ["- Vazio -"])
                    if st.button("Confirmar Exclusão da Exceção") and del_fasc != "- Selecione -":
                        cursor.execute("DELETE FROM itens_ignorados_auditoria WHERE codigo = %s", (del_fasc,))
                        conn.commit(); st.rerun()
                        
            # --- GESTÃO DE CATEGORIAS DE PRODUTO ---
            elif cat_manut == "Categorias de Produto":
                st.write("**Cadastro de Categorias de Produto (Para SO/WO)**")
                with st.form("form_cat_prod", clear_on_submit=True):
                    add_cat = st.text_input("Nova Categoria (Ex: SmartClad, AegisPlus L):")
                    if st.form_submit_button("➕ Salvar Categoria", type="primary"):
                        if add_cat:
                            cursor.execute("INSERT INTO categorias_produto (categoria) VALUES (%s) ON CONFLICT (categoria) DO NOTHING", (add_cat.strip(),))
                            conn.commit()
                            st.success("✔️ Categoria cadastrada com sucesso!")
                            st.rerun()
                            
                st.write("**Categorias Cadastradas:**")
                df_cats_view = pd.read_sql_query("SELECT categoria as \"Categoria\" FROM categorias_produto ORDER BY categoria", engine)
                st.dataframe(df_cats_view, width="stretch", hide_index=True)
                
                with st.expander("🗑️ Excluir Categoria"):
                    del_cat = st.selectbox("Selecione a categoria para excluir:", ["- Selecione -"] + df_cats_view['Categoria'].tolist() if not df_cats_view.empty else ["- Vazio -"])
                    if st.button("Confirmar Exclusão") and del_cat != "- Selecione -":
                        cursor.execute("DELETE FROM categorias_produto WHERE categoria = %s", (del_cat,))
                        conn.commit()
                        st.success("Categoria excluída!")
                        st.rerun()
# ------------------------------------------
# ABA: RELATÓRIOS PDF 
# ------------------------------------------
elif menu_selecionado == "📑 Relatórios PDF Retrabalhos":
    if user_role == "viewer":
        st.error("🔒 Acesso Restrito - Modo de Visualização Gerencial (Apenas Leitura)")
    else:
        st.markdown("### 📄 Relatório Executivo de Retrabalhos e Paradas (PDF)")
        st.write("O sistema unificará automaticamente apontamentos fragmentados (mesma WO, operador e observação) em uma única ocorrência no relatório.")
        
        df_projetos_re = pd.read_sql_query("""
            SELECT DISTINCT a.so, p.customer 
            FROM apontamentos a
            LEFT JOIN projetos p ON a.so = p.so
            WHERE a.tipo IN ('Retrabalho', 'Parada') AND a.so != 'N/A'
        """, engine)
        
        if df_projetos_re.empty:
            st.info("Nenhum retrabalho ou parada vinculada a projeto registrada no sistema até o momento.")
        else:
            opcoes_so = []
            for _, r in df_projetos_re.iterrows():
                cliente = r['customer'] if pd.notna(r['customer']) else "Desconhecido"
                opcoes_so.append(f"{r['so']} - {cliente}")
                
            so_pdf_sel = st.selectbox("Selecione a Ordem de Venda (SO) para o Relatório:", list(dict.fromkeys(opcoes_so)))

            if st.button("⚙️ Processar e Gerar PDF", type="primary", width="stretch"):
                try:
                    from fpdf import FPDF
                    
                    so_clean = so_pdf_sel.split(" - ")[0]
                    
                    query_sql = """
                    SELECT * FROM apontamentos 
                    WHERE so=%(so_clean)s AND tipo IN ('Retrabalho', 'Parada') 
                    """
                    df_ret = pd.read_sql_query(query_sql, engine, params={"so_clean": so_clean})
                    
                    if not df_ret.empty:
                        df_ret['data_dt'] = pd.to_datetime(df_ret['data_registro'], format='%d/%m/%Y')
                        df_ret = df_ret.fillna('N/A')
                        
                        df_ret['total_horas'] = df_ret['horas_normais'].astype(float) + df_ret['he_50'].astype(float) + df_ret['he_100'].astype(float)
                        
                        df_grouped = df_ret.groupby(
                            ['tipo', 'wo', 'operador', 'unidade', 'tipo_erro', 'causador_erro', 'atividade', 'descricao']
                        ).agg(
                            qtd_apontamentos=('id', 'count'),
                            primeiro_id=('id', 'first'),
                            total_horas=('total_horas', 'sum'),
                            data_min=('data_dt', 'min'),
                            data_max=('data_dt', 'max'),
                            foto_path=('foto_path', 'first'),
                            foto_depois_path=('foto_depois_path', 'first')
                        ).reset_index()
                        
                        df_grouped = df_grouped.sort_values(by=['data_min', 'tipo'])
                        
                        total_h_ret = round(df_grouped[df_grouped['tipo'] == 'Retrabalho']['total_horas'].sum(), 2)
                        total_h_parada = round(df_grouped[df_grouped['tipo'] == 'Parada']['total_horas'].sum(), 2)

                        class PDFReport(FPDF):
                            def header(self):
                                self.set_font("Arial", 'B', 12)
                                self.cell(0, 6, txt=limpa_texto_pdf("Relatorio de Perdas: Retrabalho e Paradas"), ln=True, align='C')
                                
                                self.set_font("Arial", 'B', 9)
                                self.cell(0, 5, txt=limpa_texto_pdf(f"Projeto (SO): {so_pdf_sel}"), ln=True, align='C')
                                
                                self.set_font("Arial", 'B', 9)
                                self.set_text_color(200, 0, 0)
                                self.cell(95, 5, txt=limpa_texto_pdf(f"Retrabalho: {total_h_ret}h"), align='R')
                                self.set_text_color(200, 100, 0)
                                self.cell(95, 5, txt=limpa_texto_pdf(f" | Paradas: {total_h_parada}h"), ln=True, align='L')
                                
                                self.set_text_color(0, 0, 0)
                                self.line(10, self.get_y()+1, 200, self.get_y()+1)
                                self.ln(4)

                            def footer(self):
                                self.set_y(-15)
                                self.set_font("Arial", 'I', 8)
                                self.cell(0, 10, f"Pagina {self.page_no()}", align='C')

                        pdf = PDFReport()
                        pdf.add_page()
                        
                        for idx, row in df_grouped.iterrows():
                            is_retrabalho = row['tipo'] == 'Retrabalho'
                            espaco_necessario = 115 if is_retrabalho else 40
                            
                            if pdf.get_y() + espaco_necessario > 280:
                                pdf.add_page()
                                
                            pdf.set_font("Arial", 'B', 11)
                            
                            id_text = f"#{row['primeiro_id']}"
                            if row['qtd_apontamentos'] > 1:
                                id_text += " (Agrupado)"
                                
                            d_min = row['data_min'].strftime('%d/%m/%Y')
                            d_max = row['data_max'].strftime('%d/%m/%Y')
                            str_data = d_min if d_min == d_max else f"{d_min} a {d_max}"
                            str_horas = f"{round(row['total_horas'], 2)}h"
                            
                            if is_retrabalho:
                                pdf.set_text_color(200, 0, 0)
                                pdf.cell(0, 6, txt=limpa_texto_pdf(f"[RETRABALHO] Ref. {id_text} | WO: {row['wo']} | Data: {str_data}"), ln=True)
                                pdf.set_text_color(0, 0, 0)
                                
                                pdf.set_font("Arial", '', 9)
                                pdf.cell(0, 5, txt=limpa_texto_pdf(f"Operador: {row['operador']} | Erro: {row['tipo_erro']} | Causador: {row['causador_erro']}"), ln=True)
                                pdf.cell(0, 5, txt=limpa_texto_pdf(f"Total de Horas Perdidas: {str_horas} | Unidade: {row['unidade']}"), ln=True)
                                pdf.multi_cell(0, 5, txt=limpa_texto_pdf(f"Observacao: {row['descricao']}"))
                                pdf.ln(2)

                                path_a = preparar_imagem_pdf(row['foto_path'])
                                path_d = preparar_imagem_pdf(row['foto_depois_path'])

                                if path_a:
                                    pdf.cell(90, 5, txt="Evidencia: ANTES", ln=False, align='C')
                                if path_d:
                                    pdf.cell(90, 5, txt="Evidencia: DEPOIS", ln=True, align='C')
                                elif path_a and not path_d:
                                    pdf.ln(5)
                                else:
                                    pdf.ln(5)

                                y_img = pdf.get_y()
                                altura_imagem = 64
                                has_img = False
                                
                                if path_a:
                                    try:
                                        pdf.image(path_a, x=15, y=y_img, w=85, h=altura_imagem)
                                        has_img = True
                                    except Exception:
                                        pdf.text(x=20, y=y_img + 30, txt="[Imagem ANTES Corrompida]")
                                        has_img = True
                                        
                                if path_d:
                                    try:
                                        pdf.image(path_d, x=110, y=y_img, w=85, h=altura_imagem)
                                        has_img = True
                                    except Exception:
                                        pdf.text(x=115, y=y_img + 30, txt="[Imagem DEPOIS Corrompida]")
                                        has_img = True

                                if has_img:
                                    pdf.set_y(y_img + altura_imagem + 5)
                                else:
                                    pdf.set_y(y_img + 2)
                                    
                            elif row['tipo'] == 'Parada':
                                pdf.set_text_color(200, 100, 0)
                                pdf.cell(0, 6, txt=limpa_texto_pdf(f"[PARADA] Ref. {id_text} | WO: {row['wo']} | Data: {str_data}"), ln=True)
                                pdf.set_text_color(0, 0, 0)
                                
                                pdf.set_font("Arial", '', 9)
                                pdf.cell(0, 5, txt=limpa_texto_pdf(f"Operador: {row['operador']} | Categoria: {row['atividade']}"), ln=True)
                                pdf.cell(0, 5, txt=limpa_texto_pdf(f"Total de Horas Paradas: {str_horas} | Unidade: {row['unidade']}"), ln=True)
                                pdf.multi_cell(0, 5, txt=limpa_texto_pdf(f"Motivo / Observacao: {row['descricao']}"))
                                pdf.ln(4)

                            pdf.line(10, pdf.get_y(), 200, pdf.get_y())
                            pdf.ln(6)

                        try: pdf_bytes = pdf.output(dest='S').encode('latin-1')
                        except: pdf_bytes = bytes(pdf.output())

                        st.download_button(label="📥 Baixar PDF do Relatório", data=pdf_bytes, file_name=f"Relatorio_Perdas_SO_{so_clean}.pdf", mime="application/pdf", width="stretch")
                        st.success("✔️ Relatório Inteligente compilado com sucesso!")

                except ImportError:
                    st.error("❌ A biblioteca FPDF não está instalada. Abra o terminal e execute: pip install fpdf")
                except Exception as e:
                    st.error(f"❌ Ocorreu um erro técnico na geração do documento: {e}")

# ------------------------------------------
# ABA: AUDITORIA 3-WAY & RELATÓRIO PDF EXECUTIVO
# ------------------------------------------
elif menu_selecionado == "📊 Auditoria BOM vs Real":
    st.markdown("## 📊 Auditoria de Custos por Projeto")
    st.write("Compare a **BOM Inicial** com a **BOM Final** e o **Consumo Real** para isolar desvios e causas raízes.")

    df_params = pd.read_sql_query("SELECT parametro, valor FROM parametros_custos", engine)
    dict_params = dict(zip(df_params['parametro'], df_params['valor']))
    t_hh = float(dict_params.get('taxa_hh', 77.17))
    t_oh = float(dict_params.get('taxa_oh', 1.7569))

    with st.expander("📁 1. Carregamento de Planilhas e Identificação", expanded=True):
        
        # --- NOVO: Campos de Identificação da Ordem ---
        c_id1, c_id2 = st.columns(2)
        so_auditoria = c_id1.text_input("Número da SO (Ex: 826-001175):", placeholder="Digite a SO para vincular a auditoria")
        proj_auditoria = c_id2.text_input("Nome do Projeto/Produto:", placeholder="Ex: SMARTVAC 17.5 kV")
        st.markdown("---")
        # ----------------------------------------------
        
        c_up1, c_up2, c_up3, c_up4 = st.columns(4)
        file_bom_ini = c_up1.file_uploader("BOM Inicial (Opcional)", type=['xlsx', 'csv'])
        file_bom_fin = c_up2.file_uploader("BOM Final / Atual*", type=['xlsx', 'csv'])
        file_real = c_up3.file_uploader("Consumo Real*", type=['xlsx', 'csv'])
        file_cost = c_up4.file_uploader("Price Calculation (Custo WO)", type=['xlsx', 'csv'])

        if st.button("🚀 Processar Análise Executiva", type="primary", use_container_width=True):
            if not file_bom_fin or not file_real:
                st.error("❌ A BOM Final e o Consumo Real são obrigatórios para a análise.")
            elif not so_auditoria.strip() or not proj_auditoria.strip():
                st.error("❌ Por favor, preencha o Número da SO e o Nome do Projeto antes de processar.")
            else:
                with st.spinner("Processando motor financeiro..."):
                    try:
                        # Leitura BOM Final
                        df_fin = pd.read_csv(file_bom_fin, sep=';', encoding='latin1') if file_bom_fin.name.endswith('.csv') else pd.read_excel(file_bom_fin)
                        df_fin.columns = df_fin.columns.str.strip()
                        if 'Cost per unit' in df_fin.columns and 'Cost price per unit' not in df_fin.columns:
                            df_fin.rename(columns={'Cost per unit': 'Cost price per unit'}, inplace=True)
                        df_fin['Item/Resource'] = df_fin['Item/Resource'].astype(str).str.strip()
                        
                        agg_fin = {'Consumption per lot size': 'sum', 'Cost price per unit': 'max', 'Description': 'first'}
                        if 'Processing method' in df_fin.columns: agg_fin['Processing method'] = 'first'
                        df_bom_f = df_fin.groupby('Item/Resource').agg(agg_fin).reset_index()

                        # Leitura BOM Inicial
                        if file_bom_ini:
                            df_ini = pd.read_csv(file_bom_ini, sep=';', encoding='latin1') if file_bom_ini.name.endswith('.csv') else pd.read_excel(file_bom_ini)
                            df_ini.columns = df_ini.columns.str.strip()
                            df_ini['Item/Resource'] = df_ini['Item/Resource'].astype(str).str.strip()
                            df_bom_i = df_ini.groupby('Item/Resource')['Consumption per lot size'].sum().reset_index().rename(columns={'Consumption per lot size': 'qtd_ini'})
                        else:
                            df_bom_i = df_bom_f[['Item/Resource']].copy()
                            df_bom_i['qtd_ini'] = df_bom_f['Consumption per lot size']

                        # Leitura Consumo Real
                        df_r = pd.read_csv(file_real, sep=';', encoding='latin1') if file_real.name.endswith('.csv') else pd.read_excel(file_real)
                        df_r.columns = df_r.columns.str.strip()
                        df_r['Item number'] = df_r['Item number'].astype(str).str.strip()
                        
                        if 'Return lot ID' not in df_r.columns:
                            df_r['Return lot ID'] = None

                        df_r['qty_num_temp'] = pd.to_numeric(df_r['Quantity'], errors='coerce')
                        
                        mask_positivos = df_r['qty_num_temp'] > 0
                        mask_nao_devolucao = df_r['Return lot ID'].isna() | (df_r['Return lot ID'].astype(str).str.strip().isin(['', 'nan', 'None', 'NaN']))
                        subconjuntos_fabricados = df_r[mask_positivos & mask_nao_devolucao]['Item number'].unique().tolist()

                        def is_true_consumption(row):
                            qty = row['qty_num_temp']
                            if pd.isna(qty): return False
                            if qty < 0: return True
                            if qty > 0 and pd.notna(row['Return lot ID']) and str(row['Return lot ID']).strip() not in ['', 'nan', 'None', 'NaN']:
                                return True
                            return False

                        df_r = df_r[df_r.apply(is_true_consumption, axis=1)].copy()

                        df_r['Quantity'] = df_r['qty_num_temp'].fillna(0) * -1
                        if 'Physical cost amount' not in df_r.columns: df_r['Physical cost amount'] = 0.0
                        if 'Financial cost amount' not in df_r.columns: df_r['Financial cost amount'] = 0.0
                        if 'Adjustment' not in df_r.columns: df_r['Adjustment'] = 0.0 # <--- NOVO
                        
                        df_r['Financial cost amount'] = pd.to_numeric(df_r['Financial cost amount'], errors='coerce').fillna(0) * -1
                        df_r['Physical cost amount'] = pd.to_numeric(df_r['Physical cost amount'], errors='coerce').fillna(0) * -1
                        df_r['Adjustment'] = pd.to_numeric(df_r['Adjustment'], errors='coerce').fillna(0) * -1 # <--- NOVO

                        df_real_agg = df_r.groupby('Item number').agg({'Quantity': 'sum', 'Financial cost amount': 'sum', 'Physical cost amount': 'sum', 'Adjustment': 'sum'}).reset_index()

                        lista_ign = pd.read_sql_query("SELECT codigo FROM itens_ignorados_auditoria", engine)['codigo'].astype(str).tolist()
                        df_kbn_db = pd.read_sql_query("SELECT codigo, descricao FROM itens_kanban", engine)
                        lista_kbn = df_kbn_db['codigo'].astype(str).tolist()
                        dict_kbn = dict(zip(df_kbn_db['codigo'].astype(str), df_kbn_db['descricao'].astype(str)))

                        df_m1 = pd.merge(df_bom_f, df_bom_i, on='Item/Resource', how='outer')
                        df_res = pd.merge(df_m1, df_real_agg, left_on='Item/Resource', right_on='Item number', how='outer', suffixes=('_bom', '_real'))
                        
                        df_res['Item'] = df_res['Item/Resource'].fillna(df_res['Item number']).astype(str).str.strip()
                        df_res['Eh_Kanban'] = df_res['Item'].isin(lista_kbn)
                        
                        def resolver_descricao(r):
                            desc = r['Description']
                            if pd.isna(desc) or str(desc).strip() in ['', 'nan', 'None', 'NaN', '0', '0.0']:
                                if r['Eh_Kanban']:
                                    desc_kbn = dict_kbn.get(r['Item'])
                                    return desc_kbn if pd.notna(desc_kbn) and str(desc_kbn).strip() != '' else "Item Kanban (S/ Desc)"
                                return "Item Extra/Fábrica"
                            return desc

                        df_res['Descrição'] = df_res.apply(resolver_descricao, axis=1)
                        
                        if 'Processing method' in df_res.columns:
                            df_res['Método'] = df_res['Processing method'].fillna("N/A").astype(str).str.upper().str.strip()
                            df_res['Método'] = df_res['Método'].replace(['', 'NAN', 'NAT', 'NONE', '0', '0.0'], 'N/A')
                        else:
                            df_res['Método'] = "N/A"
                        
                        df_res = df_res[~df_res['Item'].isin(lista_ign)].copy()
                        df_res = df_res[~df_res['Método'].isin(['PHANTOM', 'ASM-PH-WO', 'BUY-SC'])].copy()

                        for col in ['Consumption per lot size', 'qtd_ini', 'Quantity', 'Financial cost amount', 'Physical cost amount', 'Adjustment', 'Cost price per unit']:
                            if col in df_res.columns: df_res[col] = pd.to_numeric(df_res[col], errors='coerce').fillna(0).astype(float)

                        # --- NOVA LÓGICA DE CUSTO REAL: Considerar o Fechamento de Estoque (Ajuste do D365) ---
                        def calc_true_cost(r):
                            total_financeiro = r['Financial cost amount'] + r['Adjustment']
                            # Se o financeiro+ajuste for zero, usa o custo físico. Caso contrário, usa o financeiro ajustado.
                            return abs(total_financeiro) if total_financeiro != 0 else abs(r['Physical cost amount'])
                            
                        df_res['Custo Real Total'] = df_res.apply(calc_true_cost, axis=1)
                        
                        def calcular_custo_unitario(r):
                            if r['Quantity'] != 0 and r['Custo Real Total'] != 0:
                                return abs(r['Custo Real Total'] / r['Quantity'])
                            return r['Cost price per unit']

                        df_res['Custo Unitário'] = df_res.apply(calcular_custo_unitario, axis=1)

                        def classificar_categoria(codigo):
                            codigo = str(codigo).upper()
                            if codigo.startswith('270') or codigo.startswith('271') or codigo.startswith('272'): return "Fixação (Parafusos/Porcas)"
                            elif codigo.startswith('123'): return "Conectores e Terminais"
                            elif codigo.startswith('292'): return "Identificadores/Etiquetas"
                            elif 'CK' in codigo or codigo.startswith('723'): return "Cobre e Barramentos"
                            elif codigo.startswith('121') or codigo.startswith('122') or codigo.startswith('137'): return "Chapas Mecânicas (Aço)"
                            elif codigo.startswith('840') or codigo.startswith('842'): return "Componentes Elétricos"
                            else: return "Outros Materiais (Diversos)"

                        df_res['Categoria Material'] = df_res['Item'].apply(classificar_categoria)
                        
                        df_res['Desvio Engenharia'] = df_res['Consumption per lot size'] - df_res['qtd_ini']
                        df_res['Desvio Fábrica'] = df_res['Quantity'] - df_res['Consumption per lot size'] 
                        
                        def classificar_status(r):
                            if r['Eh_Kanban']: return "Consumo Kanban"
                            if r['Item'] in subconjuntos_fabricados: return "Ignorado (Subconjunto Fábrica)"
                                
                            metodo = r['Método']
                            if metodo == 'N/A':
                                if r['qtd_ini'] > 0 or r['Consumption per lot size'] > 0: return "Ignorado (Mão de Obra / Serviço)"
                            if r['Consumption per lot size'] == 0 and r['Quantity'] > 0: return "Alerta: Consumido após Remoção"
                            
                            if r['Desvio Fábrica'] > 0.001: return "Consumo Excedente"
                            if r['Desvio Fábrica'] < -0.001: return "Consumo Abaixo da Qtd BOM"
                            
                            if r['Desvio Engenharia'] > 0.001:
                                if r['qtd_ini'] == 0: return "BOM: Adicionado no Escopo"
                                else: return "BOM: Aumento de Qtd"
                            if r['Desvio Engenharia'] < -0.001:
                                if r['Consumption per lot size'] == 0: return "BOM: Removido do Escopo"
                                else: return "BOM: Redução de Qtd"
                                
                            return "Conforme"

                        df_res['Status'] = df_res.apply(classificar_status, axis=1)
                        
                        def calcular_qtd_divergencia(r):
                            if str(r['Status']).startswith('BOM:'): return r['Desvio Engenharia']
                            if 'Consumo Excedente' in r['Status'] or 'Consumo Abaixo' in r['Status'] or 'Alerta' in r['Status']: return r['Desvio Fábrica']
                            return 0.0

                        df_res['Qtd Divergência'] = df_res.apply(calcular_qtd_divergencia, axis=1)
                        
                        def calcular_impacto(r):
                            return r['Qtd Divergência'] * r['Custo Unitário']
                                
                        df_res['Impacto Financeiro (R$)'] = df_res.apply(calcular_impacto, axis=1)
                        df_res['Motivo'] = "Não Informado"
                        
                        # --- NOVO: PROCESSAMENTO DO PRICE CALCULATION (PLANEJADO) ---
                        dict_custos_plan = {'Labor Cost': 0.0, 'Labour OH': 0.0, 'Material Cost': 0.0}
                        if file_cost:
                            df_cost_plan = pd.read_csv(file_cost, sep=';', encoding='latin1') if file_cost.name.endswith('.csv') else pd.read_excel(file_cost)
                            df_cost_plan.columns = df_cost_plan.columns.str.strip()
                            if 'Code' in df_cost_plan.columns and 'Total' in df_cost_plan.columns:
                                df_cost_plan['Code'] = df_cost_plan['Code'].astype(str).str.strip()
                                
                                val_labor = df_cost_plan.loc[df_cost_plan['Code'] == 'Labor Cost', 'Total'].max()
                                if pd.notna(val_labor): dict_custos_plan['Labor Cost'] = float(val_labor)
                                
                                val_oh = df_cost_plan.loc[df_cost_plan['Code'] == 'Labour OH', 'Total'].max()
                                if pd.notna(val_oh): dict_custos_plan['Labour OH'] = float(val_oh)
                                
                                # --- LÓGICA CORRIGIDA: MATERIAL TOTAL DO PROJETO ---
                                # Soma do "Raw Material Cost" com "Sub-assembly Cost" (excluindo SubContracting)
                                val_raw = df_cost_plan.loc[df_cost_plan['Code'] == 'Raw Material Cost', 'Total'].max()
                                val_sub_asm = df_cost_plan.loc[df_cost_plan['Code'] == 'Sub-assembly Cost', 'Total'].max()
                                
                                raw_cost = float(val_raw) if pd.notna(val_raw) else 0.0
                                sub_asm_cost = float(val_sub_asm) if pd.notna(val_sub_asm) else 0.0
                                
                                dict_custos_plan['Material Cost'] = raw_cost + sub_asm_cost
                        # ------------------------------------------------------------
                        
                        st.session_state['res_audit_3way'] = df_res
                        st.session_state['nome_bom_base'] = file_bom_fin.name
                        st.session_state['custos_plan_d365'] = dict_custos_plan
                        
                        # --- NOVO: Salvando a SO e Nome do Projeto na Sessão ---
                        st.session_state['so_auditoria_atual'] = so_auditoria.strip()
                        st.session_state['proj_auditoria_atual'] = proj_auditoria.strip()
                        # -------------------------------------------------------
                        
                        st.success("✔️ Processamento concluído com sucesso!")
                    except Exception as e:
                        st.error(f"Erro ao processar planilhas: {e}")

    # --- DASHBOARD EXECUTIVO ---
    if 'res_audit_3way' in st.session_state:
        df_final = st.session_state['res_audit_3way']
        if 'Eh_Kanban' not in df_final.columns: df_final['Eh_Kanban'] = False
        if 'Qtd Divergência' not in df_final.columns: df_final['Qtd Divergência'] = 0.0
            
        st.markdown("---")
        st.markdown("### 📈 Painel Analítico de Custos")
        
        mask_mat = (df_final['Item'].str.upper() != 'MANUFACTURING OVERHEAD') & (~df_final['Status'].str.startswith('Ignorado'))
        custo_total_mat = df_final[mask_mat]['Custo Real Total'].sum()
        custo_kbn = df_final[df_final['Eh_Kanban'] == True]['Custo Real Total'].sum()
        pct_kbn = (custo_kbn / custo_total_mat * 100) if custo_total_mat > 0 else 0
        
        custo_exc = df_final[df_final['Status'].isin(['Consumo Excedente', 'Alerta: Consumido após Remoção'])]['Impacto Financeiro (R$)'].sum()
        custo_eco = df_final[df_final['Status'] == 'Consumo Abaixo da Qtd BOM']['Impacto Financeiro (R$)'].sum()
        custo_eng_liq = df_final[df_final['Status'].str.contains('BOM:')]['Impacto Financeiro (R$)'].sum()
        
        qtd_oh = df_final[df_final['Item'].str.upper() == 'MANUFACTURING OVERHEAD']['Consumption per lot size'].sum()
        valor_oh = qtd_oh * t_oh
        horas_totais = qtd_oh / t_hh if t_hh > 0 else 0

        # =====================================================================
        # INÍCIO DO CÓDIGO DO PASSO 3 (LÓGICA CORRIGIDA: BOM vs ERP)
        # =====================================================================
        custos_plan = st.session_state.get('custos_plan_d365', {'Labor Cost': 0.0, 'Labour OH': 0.0, 'Material Cost': 0.0})
        
        # 1. Custo Realizado (Fechamento do ERP - Tabela de Custo WO)
        real_labor = custos_plan['Labor Cost']
        real_oh = custos_plan['Labour OH']
        real_mat = custos_plan['Material Cost']
        
        # 2. Custo Planejado (Calculado pelo App via BOM e Consumo Industrial)
        plan_labor = horas_totais * t_hh
        plan_oh = valor_oh
        plan_mat = custo_total_mat
        
        # 3. Cálculo de Variância (Realizado - Planejado)
        # Positivo = Gastou a mais (Prejuízo) | Negativo = Gastou a menos (Economia)
        delta_labor = real_labor - plan_labor
        delta_oh = real_oh - plan_oh
        delta_mat = real_mat - plan_mat
        
        st.markdown("### ⚖️ Auditoria de Variância (Fechamento ERP vs Planejado BOM)")
        
        col_v1, col_v2, col_v3 = st.columns(3)
        col_v1.metric("Mão de Obra (Labor Cost)", f"R$ {real_labor:,.2f}", f"Desvio: R$ {delta_labor:,.2f}", delta_color="inverse")
        col_v2.metric("Indiretos (Labour OH)", f"R$ {real_oh:,.2f}", f"Desvio: R$ {delta_oh:,.2f}", delta_color="inverse")
        col_v3.metric("Total Material (Fechamento)", f"R$ {real_mat:,.2f}", f"Desvio: R$ {delta_mat:,.2f}", delta_color="inverse")
        
        # 4. Caixa de Justificativa se houver estouro de orçamento
        justificativa_desvio = "Sem desvios significativos no orçamento global."
        tem_estouro = delta_labor > 0 or delta_mat > 0 or delta_oh > 0
        
        if tem_estouro:
            st.error("⚠️ **Alerta Financeiro:** O Custo Realizado no ERP superou o Planejado na BOM (Estouro de Orçamento). É obrigatório justificar o desvio abaixo.")
            justificativa_desvio = st.text_area("Justificativa Técnica para o Estouro de Orçamento (Labor/Material/OH):", value=st.session_state.get('just_variancia', ''))
            st.session_state['just_variancia'] = justificativa_desvio

        st.markdown("---")
        # =====================================================================
        # FIM DO CÓDIGO DO PASSO 3
        # =====================================================================

        c1, c2, c3, c4 = st.columns(4)
        c1.metric("Custo Total Material", f"R$ {custo_total_mat:,.2f}")
        c2.metric("Proporção Kanban", f"R$ {custo_kbn:,.2f}", f"{pct_kbn:.1f}% do Custo Mat.", delta_color="off")
        c3.metric("Desperdício de Fábrica", f"R$ {custo_exc:,.2f}", f"Economia: R$ {custo_eco:+,.2f}", delta_color="inverse")
        c4.metric("Diverg. LÍQUIDA BOM", f"R$ {custo_eng_liq:+,.2f}", "Balanço: Adições vs Remoções", delta_color="off")

        itens_sem_custo = df_final[(df_final['Quantity'] > 0) & (df_final['Custo Unitário'] == 0) & (~df_final['Eh_Kanban'])]
        qtd_sem_custo = len(itens_sem_custo)
        
        if qtd_sem_custo > 0:
            # Extrai a lista de itens com problema e junta com vírgulas
            lista_itens_zero = ", ".join(itens_sem_custo['Item'].astype(str).tolist())
            
            st.warning(f"⚠️ **Alerta de Precificação:** Detectamos {qtd_sem_custo} item(ns) consumido(s) pela fábrica com Custo Unitário R$ 0,00 no sistema (ERP/BOM).\n\n**Itens afetados:** `{lista_itens_zero}`")

        # --- MAPA DE CORES UNIVERSAL (TELA E PDF) ---
        mapa_cores = {
            "Conforme": "#2ca02c",                      # Verde Forte
            "Consumo Kanban": "#1f77b4",                # Azul Clássico
            "Consumo Abaixo da Qtd BOM": "#98df8a",     # Verde Claro (Economia)
            "BOM: Adicionado no Escopo": "#d62728",     # Vermelho (Aumento de Custo)
            "BOM: Aumento de Qtd": "#ff9896",           # Vermelho Claro
            "Consumo Excedente": "#ff7f0e",             # Laranja (Alerta)
            "BOM: Redução de Qtd": "#9467bd",           # Roxo
            "Alerta: Consumido após Remoção": "#7f7f7f" # Cinza
        }

        # -------------------------------------------------------------
        # DESENHO DOS DOIS GRÁFICOS LADO A LADO (INDUSTRIAL vs FINANCEIRO)
        # -------------------------------------------------------------
        col_graf1, col_graf2 = st.columns(2)
        
        # Filtramos para remover "Ignorado" de ambos os gráficos
        df_graficos = df_final[~df_final['Status'].str.startswith('Ignorado')].copy()

        with col_graf1:
            # GRÁFICO 1: QUANTITATIVO (Por número de Itens - Realidade de Fábrica)
            df_pie_qtd = df_graficos.groupby('Status')['Item'].count().reset_index()
            if not df_pie_qtd.empty:
                total_itens = df_pie_qtd['Item'].sum()
                df_pie_qtd['Porcentagem'] = (df_pie_qtd['Item'] / total_itens * 100).round(1)
                df_pie_qtd['Rotulo_Personalizado'] = df_pie_qtd['Status'] + " (" + df_pie_qtd['Porcentagem'].astype(str) + "%)"
                
                fig_pie_qtd = px.pie(df_pie_qtd, names='Status', values='Item', hole=0.55, title="Conformidade Industrial (Por Qtd. de Itens)", color='Status', color_discrete_map=mapa_cores, custom_data=['Rotulo_Personalizado'])
                fig_pie_qtd.update_traces(textinfo='none', hovertemplate="%{customdata[0]}<extra></extra>")
                
                for i, trace in enumerate(fig_pie_qtd.data[0].labels):
                    rotulo_correto = df_pie_qtd[df_pie_qtd['Status'] == trace]['Rotulo_Personalizado'].values[0]
                    fig_pie_qtd.data[0].labels[i] = rotulo_correto
                
                fig_pie_qtd.update_layout(showlegend=True, legend=dict(orientation="h", yanchor="top", y=-0.1, xanchor="center", x=0.5, title=""), margin=dict(t=40, b=80, l=0, r=0))
                st.plotly_chart(fig_pie_qtd, use_container_width=True)

        with col_graf2:
            # GRÁFICO 2: FINANCEIRO (Por Custo Total R$ - Realidade Executiva)
            df_pie_fin = df_graficos.groupby('Status')['Custo Real Total'].sum().reset_index()
            if not df_pie_fin.empty:
                total_custo = df_pie_fin['Custo Real Total'].sum()
                df_pie_fin['Porcentagem'] = (df_pie_fin['Custo Real Total'] / total_custo * 100).round(1)
                df_pie_fin['Rotulo_Personalizado'] = df_pie_fin['Status'] + " (" + df_pie_fin['Porcentagem'].astype(str) + "%)"
                
                fig_pie_fin = px.pie(df_pie_fin, names='Status', values='Custo Real Total', hole=0.55, title="Conformidade Financeira (Por Custo R$)", color='Status', color_discrete_map=mapa_cores, custom_data=['Rotulo_Personalizado'])
                fig_pie_fin.update_traces(textinfo='none', hovertemplate="%{customdata[0]}<extra></extra>")
                
                for i, trace in enumerate(fig_pie_fin.data[0].labels):
                    rotulo_correto = df_pie_fin[df_pie_fin['Status'] == trace]['Rotulo_Personalizado'].values[0]
                    fig_pie_fin.data[0].labels[i] = rotulo_correto
                
                fig_pie_fin.update_layout(showlegend=True, legend=dict(orientation="h", yanchor="top", y=-0.1, xanchor="center", x=0.5, title=""), margin=dict(t=40, b=80, l=0, r=0))
                st.plotly_chart(fig_pie_fin, use_container_width=True)
        # -------------------------------------------------------------

        st.markdown("---")
        st.markdown("### 📋 Classificação Analítica")
        st.write("Classifique a Causa Raiz de cada anomalia. O gráfico gerencial e o PDF serão gerados com base nestes motivos.")
        
        df_motivos_db = pd.read_sql_query("SELECT motivo FROM motivos_auditoria ORDER BY motivo", engine)
        opcoes_motivo = ["Não Informado"] + df_motivos_db['motivo'].tolist() if not df_motivos_db.empty else ["Não Informado", "Scrap / Refugo", "Ajuste de Projeto"]
        
        col_config = {
            "Item": st.column_config.TextColumn(disabled=True),
            "Descrição": st.column_config.TextColumn(disabled=True),
            "Status": st.column_config.TextColumn("Status", disabled=True),
            "Qtd Divergência": st.column_config.NumberColumn("Saldo Qtd", format="%+.2f", disabled=True),
            "Impacto Financeiro (R$)": st.column_config.NumberColumn("Impacto (R$)", format="R$ %+.2f", disabled=True), 
            "Motivo": st.column_config.SelectboxColumn("Causa Raiz", options=opcoes_motivo, required=True)
        }

        dict_exc, dict_eco, dict_eng = {}, {}, {}

        mask_exc = df_final['Status'].isin(['Consumo Excedente', 'Alerta: Consumido após Remoção'])
        if mask_exc.any():
            st.markdown("#### 📉 1. Consumo Excedente")
            df_exc = df_final[mask_exc][['Item', 'Descrição', 'Status', 'Qtd Divergência', 'Impacto Financeiro (R$)', 'Motivo']].copy()
            df_exc['Impacto_Abs'] = df_exc['Impacto Financeiro (R$)'].abs()
            df_exc = df_exc.sort_values(by='Impacto_Abs', ascending=False).drop(columns=['Impacto_Abs'])
            tab_exc = st.data_editor(df_exc, column_config=col_config, use_container_width=True, hide_index=True, key="tab_exc")
            dict_exc = dict(zip(tab_exc['Item'], tab_exc['Motivo']))

        mask_eco = df_final['Status'] == 'Consumo Abaixo da Qtd BOM'
        if mask_eco.any():
            st.markdown("#### 📈 2. Consumo Abaixo do Previsto na BOM")
            df_eco = df_final[mask_eco][['Item', 'Descrição', 'Status', 'Qtd Divergência', 'Impacto Financeiro (R$)', 'Motivo']].copy()
            df_eco['Impacto_Abs'] = df_eco['Impacto Financeiro (R$)'].abs()
            df_eco = df_eco.sort_values(by='Impacto_Abs', ascending=False).drop(columns=['Impacto_Abs'])
            tab_eco = st.data_editor(df_eco, column_config=col_config, use_container_width=True, hide_index=True, key="tab_eco")
            dict_eco = dict(zip(tab_eco['Item'], tab_eco['Motivo']))

        mask_eng = df_final['Status'].str.contains('BOM:')
        if mask_eng.any():
            st.markdown("#### 📐 3. Divergências de Estrutura (BOM)")
            df_eng = df_final[mask_eng][['Item', 'Descrição', 'Status', 'Qtd Divergência', 'Impacto Financeiro (R$)', 'Motivo']].copy()
            df_eng['Impacto_Abs'] = df_eng['Impacto Financeiro (R$)'].abs()
            df_eng = df_eng.sort_values(by='Impacto_Abs', ascending=False).drop(columns=['Impacto_Abs'])
            tab_eng = st.data_editor(df_eng, column_config=col_config, use_container_width=True, hide_index=True, key="tab_eng")
            dict_eng = dict(zip(tab_eng['Item'], tab_eng['Motivo']))

        dict_all = {**dict_exc, **dict_eco, **dict_eng}
        df_final['Motivo'] = df_final.apply(lambda r: dict_all.get(r['Item'], r['Motivo']), axis=1)

        st.markdown("---")
        st.markdown("### 📊 Visão Gerencial: Impacto Financeiro por Causa Raiz")
        
        mask_motivo_grafico = (df_final['Status'].str.contains('Consumo Excedente|Consumo Abaixo da Qtd BOM|BOM:|Alerta:')) & (df_final['Motivo'] != 'Não Informado')
        df_graf_motivos = df_final[mask_motivo_grafico].copy()
        
        if not df_graf_motivos.empty:
            df_agrupado_motivos = df_graf_motivos.groupby('Motivo')['Impacto Financeiro (R$)'].sum().reset_index()
            df_agrupado_motivos = df_agrupado_motivos.sort_values(by='Impacto Financeiro (R$)', ascending=True)
            
            # Formatação do texto arredondado
            df_agrupado_motivos['text_fmt'] = df_agrupado_motivos['Impacto Financeiro (R$)'].apply(lambda x: f"R$ {x:+,.0f}")
            
            # Criando a lista de cores no mesmo padrão do PDF (Verde para Economia, Vermelho para Prejuízo)
            cores_plotly = ['#d62728' if val > 0 else '#2ca02c' for val in df_agrupado_motivos['Impacto Financeiro (R$)']]
            
            # Desenhando o gráfico com Go (Graph Objects) para ter controle absoluto das cores
            fig_mot = go.Figure(go.Bar(
                x=df_agrupado_motivos['Impacto Financeiro (R$)'],
                y=df_agrupado_motivos['Motivo'],
                orientation='h',
                text=df_agrupado_motivos['text_fmt'],
                textposition='outside',
                marker_color=cores_plotly
            ))
            
            # Adicionando a linha do Zero central como no PDF
            fig_mot.add_vline(x=0, line_width=1, line_dash="dash", line_color="black")
            
            fig_mot.update_layout(
                title="Soma de Impacto por Motivo Classificado", 
                yaxis=dict(title=""), 
                xaxis=dict(title="Impacto Financeiro (R$)"), 
                margin=dict(t=40, b=10, l=150)
            )
            
            st.plotly_chart(fig_mot, use_container_width=True)
        else:
            st.info("💡 Classifique os motivos nas tabelas acima para gerar o gráfico executivo de Causas Raízes.")

        st.markdown("---")
        st.markdown("### 💾 Salvar e Exportar Auditoria")
        
        col_b1, col_b2 = st.columns(2)
        
        if col_b1.button("📥 Gravar Histórico no Banco (Com Justificativas)", type="primary", use_container_width=True):
            with st.spinner("Gravando desvios, totalizadores e motivos..."):
                
                so_salvar = st.session_state.get('so_auditoria_atual', 'N/A')
                proj_salvar = st.session_state.get('proj_auditoria_atual', 'N/A')
                texto_justificativa = st.session_state.get('just_variancia', '')

                # 1. PREPARAÇÃO DO BANCO DE DADOS (Com proteção de Transação)
                conn.rollback() # Limpa qualquer erro prévio pendente no banco
                
                # Cria a tabela Macro se não existir (Prefixo public. adicionado)
                cursor.execute('''
                    CREATE TABLE IF NOT EXISTS public.auditoria_financeira_macro (
                        id SERIAL PRIMARY KEY,
                        data_auditoria TIMESTAMP,
                        so TEXT,
                        nome_projeto TEXT,
                        plan_labor NUMERIC,
                        real_labor NUMERIC,
                        delta_labor NUMERIC,
                        plan_oh NUMERIC,
                        real_oh NUMERIC,
                        delta_oh NUMERIC,
                        plan_mat NUMERIC,
                        real_mat NUMERIC,
                        delta_mat NUMERIC,
                        justificativa TEXT
                    )
                ''')
                conn.commit()

                # Adiciona colunas novas com tratamento individual para não travar o banco
                for col_name in ['motivo', 'so', 'nome_projeto']:
                    try: 
                        cursor.execute(f"ALTER TABLE public.auditoria_3vias_historico ADD COLUMN {col_name} TEXT")
                        conn.commit()
                    except:
                        conn.rollback() # Se a coluna já existir, ele cancela o erro e segue a vida
                
                # 2. GRAVAÇÃO MACRO (Totais Financeiros e Justificativa)
                cursor.execute("""
                    INSERT INTO public.auditoria_financeira_macro 
                    (data_auditoria, so, nome_projeto, plan_labor, real_labor, delta_labor, plan_oh, real_oh, delta_oh, plan_mat, real_mat, delta_mat, justificativa)
                    VALUES (CURRENT_TIMESTAMP AT TIME ZONE 'America/Sao_Paulo', %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """, (
                    so_salvar, proj_salvar, 
                    float(plan_labor), float(real_labor), float(delta_labor),
                    float(plan_oh), float(real_oh), float(delta_oh),
                    float(plan_mat), float(real_mat), float(delta_mat),
                    texto_justificativa
                ), prepare=False) # <--- CORREÇÃO: prepare=False adicionado
                
                # 3. GRAVAÇÃO MICRO (Itens detalhados com desvio)
                df_gravar = df_final[df_final['Status'].str.contains('Consumo Excedente|Consumo Abaixo da Qtd BOM|BOM:|Alerta:')]
                for _, r in df_gravar.iterrows():
                    cursor.execute("""
                        INSERT INTO public.auditoria_3vias_historico 
                        (data_auditoria, item, descricao, qtd_bom_inicial, qtd_bom_final, qtd_real, desvio_engenharia, desvio_fabrica, valor_impacto, status, motivo, so, nome_projeto)
                        VALUES (CURRENT_TIMESTAMP AT TIME ZONE 'America/Sao_Paulo', %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    """, (
                        r['Item'], r['Descrição'], float(r['qtd_ini']), float(r['Consumption per lot size']), 
                        float(r['Quantity']), float(r['Desvio Engenharia']), float(r['Desvio Fábrica']), 
                        float(r['Impacto Financeiro (R$)']), r['Status'], r['Motivo'], so_salvar, proj_salvar
                    ), prepare=False) # <--- CORREÇÃO: prepare=False adicionado
                
                conn.commit()
                st.success(f"✔️ Auditoria Completa da SO {so_salvar} gravada com sucesso! (Resumo Financeiro + {len(df_gravar)} itens com desvio)")

        if col_b2.button("📄 Gerar Relatório Executivo (PDF)", use_container_width=True):
            with st.spinner("Desenhando documento executivo..."):
                try:
                    from reportlab.lib.pagesizes import A4
                    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, PageBreak
                    from reportlab.platypus import Image as RLImage
                    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
                    from reportlab.lib import colors
                    from io import BytesIO
                    
                    pdf_buffer = BytesIO()
                    doc = SimpleDocTemplate(pdf_buffer, pagesize=A4, rightMargin=30, leftMargin=30, topMargin=30, bottomMargin=30)
                    story = []
                    styles = getSampleStyleSheet()
                    
                    cor_primaria = colors.HexColor("#003366") 
                    cor_fundo_tabela = colors.HexColor("#F8F9FA")
                    
                    title_style = ParagraphStyle(name='TitleCorp', parent=styles['Heading1'], alignment=1, spaceAfter=20, textColor=cor_primaria, fontName="Helvetica-Bold", fontSize=16)
                    subtitle_style = ParagraphStyle(name='SubCorp', parent=styles['Normal'], alignment=1, spaceAfter=25, textColor=colors.darkgrey, fontSize=10)
                    header_style = ParagraphStyle(name='HeaderCorp', parent=styles['Heading2'], spaceAfter=10, textColor=cor_primaria, fontName="Helvetica-Bold", fontSize=12, spaceBefore=15)

                    story.append(Paragraph("RELATÓRIO EXECUTIVO DE AUDITORIA FINANCEIRA", title_style))
                    
                    # --- NOVO: Cabeçalho Unificado (SO, Projeto e Emissão numa única linha) ---
                    so_pdf = st.session_state.get('so_auditoria_atual', 'N/A')
                    proj_pdf = st.session_state.get('proj_auditoria_atual', 'N/A')
                    emissao_pdf = datetime.now().strftime('%d/%m/%Y %H:%M')
                    
                    story.append(Paragraph(f"<b>SO:</b> {so_pdf} | <b>Projeto:</b> {proj_pdf} | <b>Emissão:</b> {emissao_pdf}", subtitle_style))
                    # --------------------------------------------------------------------------

                    story.append(Paragraph("1. Sumário Financeiro da Ordem", header_style))
                    
                    qtd_sem_custo_pdf = len(df_final[(df_final['Quantity'] > 0) & (df_final['Custo Unitário'] == 0) & (~df_final['Eh_Kanban'])])
                    
                    data_kpi = [
                        ["Indicador Analisado", "Valor (R$ / H)", "Detalhes / Composição"],
                        ["Manufacturing Overhead", f"R$ {valor_oh:,.2f}", f"Fator OH: {t_oh}"],
                        ["Horas Totais Planejadas", f"{horas_totais:,.2f} h", f"Fator HH: {t_hh}"],
                        ["Custo Total Material", f"R$ {custo_total_mat:,.2f}", "Material Aplicado Geral"],
                        ["Custo Consumo Kanban", f"R$ {custo_kbn:,.2f}", f"{pct_kbn:.1f}% do Custo Material"],
                        ["Desperdício de Fábrica", f"R$ {custo_exc:,.2f}", "Excedentes Operacionais e Furos"],
                        ["Economia de Fábrica", f"R$ {custo_eco:+,.2f}", "Consumo abaixo do orçado"],
                        ["Divergência Líq. BOM", f"R$ {custo_eng_liq:+,.2f}", "Balanço (Adições vs Remoções)"],
                        ["Alertas de Precificação", f"{qtd_sem_custo_pdf} Item(ns)", "Consumidos com valor de R$ 0,00"]
                    ]
                    
                    t_kpi = Table(data_kpi, colWidths=[180, 120, 180])
                    t_kpi.setStyle(TableStyle([('BACKGROUND', (0,0), (-1,0), cor_primaria), ('TEXTCOLOR', (0,0), (-1,0), colors.white), ('ALIGN', (0,0), (-1,-1), 'CENTER'), ('FONTNAME', (0,0), (-1,0), 'Helvetica-Bold'), ('FONTSIZE', (0,0), (-1,-1), 9), ('ROWBACKGROUNDS', (0,1), (-1,-1), [colors.white, cor_fundo_tabela]), ('GRID', (0,0), (-1,-1), 0.5, colors.lightgrey)]))
                    story.append(t_kpi)
                    story.append(Spacer(1, 15))

                    # =====================================================================
                    # INÍCIO DO CÓDIGO DO PASSO 4 (INSERIDO AQUI)
                    # =====================================================================
                    # --- INJEÇÃO DA VARIÂNCIA NO PDF ---
                    if plan_labor > 0 or plan_mat > 0:
                        story.append(Paragraph("1.1 Análise de Variância Orçamental (Price Calculation)", header_style))
                        
                        data_var = [
                            ["Categoria", "Planejado (BOM App)", "Realizado (D365 ERP)", "Desvio (R$)"],
                            ["Labor Cost", f"R$ {plan_labor:,.2f}", f"R$ {real_labor:,.2f}", f"R$ {delta_labor:+,.2f}"],
                            ["Labour OH", f"R$ {plan_oh:,.2f}", f"R$ {real_oh:,.2f}", f"R$ {delta_oh:+,.2f}"],
                            ["Material Total", f"R$ {plan_mat:,.2f}", f"R$ {real_mat:,.2f}", f"R$ {delta_mat:+,.2f}"]
                        ]
                        
                        t_var = Table(data_var, colWidths=[120, 120, 120, 120])
                        t_var.setStyle(TableStyle([
                            ('BACKGROUND', (0,0), (-1,0), cor_primaria), 
                            ('TEXTCOLOR', (0,0), (-1,0), colors.white), 
                            ('ALIGN', (0,0), (-1,-1), 'CENTER'), 
                            ('FONTNAME', (0,0), (-1,0), 'Helvetica-Bold'), 
                            ('FONTSIZE', (0,0), (-1,-1), 9), 
                            ('ROWBACKGROUNDS', (0,1), (-1,-1), [colors.white, cor_fundo_tabela]), 
                            ('GRID', (0,0), (-1,-1), 0.5, colors.lightgrey),
                            ('TEXTCOLOR', (3,1), (3,-1), colors.red) # Destaca o desvio a vermelho
                        ]))
                        story.append(t_var)
                        
                        if tem_estouro:
                            # Estilo personalizado para a caixa de Justificativa
                            style_justificativa = ParagraphStyle(
                                'Justificativa',
                                parent=styles['Normal'],
                                backColor=colors.HexColor("#FFF3CD"),
                                borderColor=colors.HexColor("#FFEEBA"),
                                borderWidth=1,
                                borderPadding=8,
                                spaceBefore=15,
                                spaceAfter=15,
                                fontName='Helvetica-Oblique',
                                fontSize=9,
                                textColor=colors.HexColor("#856404")
                            )
                            
                            texto_just = st.session_state.get('just_variancia', 'Nenhuma justificativa inserida.')
                            if not texto_just.strip(): texto_just = "Justificativa não fornecida pelo usuário."
                            
                            story.append(Paragraph(f"<b>Justificativa Técnica do Desvio (Estouro de Orçamento):</b><br/><br/>{texto_just}", style_justificativa))
                            
                    # =========================================================
                    # QUEBRA DE PÁGINA OBRIGATÓRIA E INCONDICIONAL
                    # Fica totalmente alinhada à esquerda com o story.append principal
                    # =========================================================
                    story.append(PageBreak())
                    
                    story.append(Paragraph("2. Diagnóstico Executivo de Causa Raiz", header_style))
                    
                    # Ajustando o tamanho da figura para evitar cortes
                    fig_pdf = plt.figure(figsize=(10, 8.5), facecolor='white')
                    gs = fig_pdf.add_gridspec(2, 2, height_ratios=[1, 1.2], hspace=0.3)
                    ax1 = fig_pdf.add_subplot(gs[0, 0]) # Pizza Esquerda (Quantitativo)
                    ax2 = fig_pdf.add_subplot(gs[0, 1]) # Pizza Direita (Financeiro)
                    ax3 = fig_pdf.add_subplot(gs[1, :]) # Barras Em Baixo (Causa Raiz)
                    
                    # --- GRÁFICO 1 (ESQUERDA): CONFORMIDADE INDUSTRIAL (Qtd Itens) ---
                    dados_q = df_graficos.groupby('Status')['Item'].count()
                    if not dados_q.empty:
                        pcts_q = 100. * dados_q.values / dados_q.values.sum()
                        labels_leg_q = [f"{idx} ({p:.1f}%)" for idx, p in zip(dados_q.index, pcts_q)]
                        cores_pie_q = [mapa_cores.get(cat, '#cccccc') for cat in dados_q.index]
                        
                        wedges_q, texts_q = ax1.pie(dados_q.values, startangle=140, colors=cores_pie_q)
                        
                        ax1.legend(wedges_q, labels_leg_q, loc="center left", bbox_to_anchor=(0.85, 0.5), fontsize=7)
                        centre_circle_q = plt.Circle((0,0), 0.55, fc='white')
                        ax1.add_artist(centre_circle_q)
                        ax1.set_title("Conformidade Industrial (Qtd. Itens)", fontsize=10, fontweight='bold', color='#003366', pad=15)

                    # --- GRÁFICO 2 (DIREITA): CONFORMIDADE FINANCEIRA (Custo R$) ---
                    dados_f = df_graficos.groupby('Status')['Custo Real Total'].sum()
                    if not dados_f.empty:
                        pcts_f = 100. * dados_f.values / dados_f.values.sum()
                        labels_leg_f = [f"{idx} ({p:.1f}%)" for idx, p in zip(dados_f.index, pcts_f)]
                        cores_pie_f = [mapa_cores.get(cat, '#cccccc') for cat in dados_f.index]
                        
                        wedges_f, texts_f = ax2.pie(dados_f.values, startangle=140, colors=cores_pie_f)
                        
                        ax2.legend(wedges_f, labels_leg_f, loc="center left", bbox_to_anchor=(0.85, 0.5), fontsize=7)
                        centre_circle_f = plt.Circle((0,0), 0.55, fc='white')
                        ax2.add_artist(centre_circle_f)
                        ax2.set_title("Conformidade Financeira (Custo R$)", fontsize=10, fontweight='bold', color='#003366', pad=15)
                        
                    # --- GRÁFICO 3 (EM BAIXO): IMPACTO POR CAUSA RAIZ ---
                    df_mot_pdf = df_final[(df_final['Status'].str.contains('Consumo Excedente|Consumo Abaixo da Qtd BOM|BOM:|Alerta:')) & (df_final['Motivo'] != 'Não Informado')].copy()
                    if not df_mot_pdf.empty:
                        df_agrup_pdf = df_mot_pdf.groupby('Motivo')['Impacto Financeiro (R$)'].sum().reset_index()
                        df_agrup_pdf = df_agrup_pdf.sort_values(by='Impacto Financeiro (R$)', ascending=True)
                        
                        y_pos = np.arange(len(df_agrup_pdf))
                        cores_barras = ['#d62728' if val > 0 else '#2ca02c' for val in df_agrup_pdf['Impacto Financeiro (R$)']]
                        
                        ax3.barh(y_pos, df_agrup_pdf['Impacto Financeiro (R$)'], color=cores_barras, height=0.5)
                        ax3.set_yticks(y_pos)
                        ax3.set_yticklabels(df_agrup_pdf['Motivo'].astype(str).tolist(), fontsize=8)
                        ax3.set_title("Impacto Financeiro por Causa Raiz", fontsize=11, fontweight='bold', color='#003366', pad=25)
                        
                        max_abs = df_agrup_pdf['Impacto Financeiro (R$)'].abs().max()
                        if max_abs == 0: max_abs = 100
                        ax3.set_xlim(-max_abs * 1.5, max_abs * 1.5)
                        ax3.axvline(0, color='black', linewidth=0.8, linestyle='--')
                        
                        ax3.spines['top'].set_visible(False)
                        ax3.spines['right'].set_visible(False)
                        ax3.spines['left'].set_visible(False)
                        
                        for i, v in enumerate(df_agrup_pdf['Impacto Financeiro (R$)']):
                            offset = max_abs * 0.05 if v >= 0 else -max_abs * 0.05
                            align = 'left' if v >= 0 else 'right'
                            ax3.text(v + offset, i, f"R$ {v:+,.0f}", color='black', va='center', ha=align, fontsize=8, fontweight='bold')
                    else:
                        ax3.text(0.5, 0.5, "Classifique os motivos na tela\npara gerar este gráfico.", ha='center', va='center', fontsize=10, color='grey')
                        ax3.axis('off')

                    fig_pdf.tight_layout(pad=3.0) 
                    buf_p = BytesIO()
                    fig_pdf.savefig(buf_p, format='png', dpi=300, bbox_inches='tight')
                    buf_p.seek(0)
                    plt.close(fig_pdf)
                    plt.clf() # Limpa a figura atual da memória
                    plt.cla() # Limpa os eixos
                    
                    story.append(RLImage(buf_p, width=520, height=416))
                    story.append(PageBreak())
                    
                    def add_tabela_pdf_motivo(df_sub, titulo):
                        if df_sub.empty: return
                        story.append(Paragraph(titulo, header_style))
                        
                        df_sub['Impacto_Abs'] = df_sub['Impacto Financeiro (R$)'].abs()
                        df_top = df_sub.sort_values(by='Impacto_Abs', ascending=False).head(20)
                        tot_val = df_sub['Impacto Financeiro (R$)'].sum()
                        
                        t_data = [["Item", "Descrição", "Saldo Qtd", "Diferença (R$)", "Causa Raiz (Motivo)"]]
                        for _, r in df_top.iterrows():
                            t_data.append([str(r['Item']), str(r['Descrição'])[:28], f"{r['Qtd Divergência']:+.2f}", f"R$ {r['Impacto Financeiro (R$)']:+,.2f}", str(r.get('Motivo', '-'))])
                        t_data.append(['', 'TOTAL GERAL DA CATEGORIA', '', f"R$ {tot_val:+,.2f}", ''])
                        
                        t = Table(t_data, colWidths=[65, 175, 60, 75, 105])
                        t.setStyle(TableStyle([('BACKGROUND', (0,0), (-1,0), cor_primaria), ('TEXTCOLOR', (0,0), (-1,0), colors.white), ('ALIGN', (0,0), (-1,-1), 'CENTER'), ('ALIGN', (1,1), (1,-1), 'LEFT'), ('FONTSIZE', (0,0), (-1,-1), 8), ('ROWBACKGROUNDS', (0,1), (-1,-2), [colors.white, cor_fundo_tabela]), ('GRID', (0,0), (-1,-2), 0.5, colors.lightgrey), ('FONTNAME', (0,0), (-1,0), 'Helvetica-Bold'), ('FONTNAME', (0,-1), (-1,-1), 'Helvetica-Bold'), ('BACKGROUND', (0,-1), (-1,-1), colors.HexColor("#E9ECEF")), ('LINEABOVE', (0,-1), (-1,-1), 1, cor_primaria)]))
                        story.append(t)
                        story.append(Spacer(1, 15))

                    df_exc = df_final[df_final['Status'].isin(['Consumo Excedente', 'Alerta: Consumido após Remoção'])].copy()
                    add_tabela_pdf_motivo(df_exc, "3.1 Detalhamento: Excedentes e Furos Operacionais")
                    
                    df_eco = df_final[df_final['Status'] == 'Consumo Abaixo da Qtd BOM'].copy()
                    add_tabela_pdf_motivo(df_eco, "3.2 Detalhamento: Consumo Abaixo do Previsto na BOM")
                    
                    df_eng = df_final[df_final['Status'].str.contains('BOM:')].copy()
                    add_tabela_pdf_motivo(df_eng, "3.3 Detalhamento: Divergências de Estrutura (BOM)")
                    
                    df_kbn_pdf = df_final[df_final['Status'] == 'Consumo Kanban'].sort_values(by='Custo Real Total', ascending=False).copy()
                    df_kbn_pdf = df_kbn_pdf[df_kbn_pdf['Quantity'] > 0].head(20)
                    
                    if not df_kbn_pdf.empty:
                        story.append(Paragraph("3.4 Detalhamento: Itens Kanban (Top 20 Custos)", header_style))
                        t_data = [["Item", "Descrição", "Qtd Consumida", "Custo Total (R$)"]]
                        for _, r in df_kbn_pdf.iterrows():
                            t_data.append([str(r['Item']), str(r['Descrição'])[:35], f"{r['Quantity']:.2f}", f"R$ {r['Custo Real Total']:,.2f}"])
                        t_data.append(['', 'TOTAL KANBAN', '', f"R$ {custo_kbn:,.2f}"])
                        
                        t = Table(t_data, colWidths=[70, 250, 70, 90])
                        t.setStyle(TableStyle([('BACKGROUND', (0,0), (-1,0), cor_primaria), ('TEXTCOLOR', (0,0), (-1,0), colors.white), ('ALIGN', (0,0), (-1,-1), 'CENTER'), ('ALIGN', (1,1), (1,-1), 'LEFT'), ('FONTSIZE', (0,0), (-1,-1), 8), ('ROWBACKGROUNDS', (0,1), (-1,-2), [colors.white, cor_fundo_tabela]), ('GRID', (0,0), (-1,-2), 0.5, colors.lightgrey), ('FONTNAME', (0,-1), (-1,-1), 'Helvetica-Bold'), ('BACKGROUND', (0,-1), (-1,-1), colors.HexColor("#E9ECEF")), ('LINEABOVE', (0,-1), (-1,-1), 1, cor_primaria)]))
                        story.append(t)

                    story.append(Spacer(1, 40))
                    sig = Table([["______________________________________", "______________________________________"], ["Responsável Técnico", "Aprovação Gerencial"]], colWidths=[240, 240])
                    sig.setStyle(TableStyle([('ALIGN', (0,0), (-1,-1), 'CENTER'), ('FONTNAME', (0,0), (-1,-1), 'Helvetica-Bold'), ('FONTSIZE', (0,0), (-1,-1), 9)]))
                    story.append(sig)

                    doc.build(story)
                    pdf_data = pdf_buffer.getvalue()

                    st.download_button(
                        label="📥 Baixar Relatório Executivo (PDF)",
                        data=pdf_data,
                        file_name=f"Relatorio_Executivo_Auditoria_{datetime.now().strftime('%Y%m%d')}.pdf",
                        mime="application/pdf",
                        type="primary"
                    )
                    st.success("✔️ Relatório PDF de Alta Gestão estruturado com sucesso!")
                except Exception as e:
                    st.error(f"❌ Erro na geração do PDF: {e}")
# Teste de conexão com o GitHub