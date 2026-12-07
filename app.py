# -*- coding: utf-8 -*-
"""
Sistema de Biblioteca Escolar
Trabalho de Desenvolvimento de Sistemas
Back-end: Python + Flask + SQLite (via SQLAlchemy)
"""

from flask import Flask, render_template, request, redirect, url_for, session, flash, send_file
from flask_sqlalchemy import SQLAlchemy
from werkzeug.security import generate_password_hash, check_password_hash
from datetime import datetime, date, timedelta
from functools import wraps
from io import BytesIO
import os
import time
import unicodedata

BASE_DIR = os.path.abspath(os.path.dirname(__file__))

app = Flask(__name__)
app.config['SECRET_KEY'] = 'troque-esta-chave-antes-de-usar-em-producao'
app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///' + os.path.join(BASE_DIR, 'biblioteca.db')
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False

db = SQLAlchemy(app)

# =========================================================
#  MODELOS (TABELAS DO BANCO DE DADOS)
# =========================================================

class Funcionario(db.Model):
    __tablename__ = 'funcionario'
    id = db.Column(db.Integer, primary_key=True)
    nome = db.Column(db.String(120), nullable=False)
    cargo = db.Column(db.String(80), nullable=False, default='Bibliotecário(a)')
    usuario = db.Column(db.String(60), unique=True, nullable=False)
    senha_hash = db.Column(db.String(255), nullable=False)
    criado_por = db.Column(db.Integer, index=True)  # id do funcionário que criou este usuário
    pergunta_seguranca = db.Column(db.String(200))   # usada na recuperação de senha
    resposta_hash = db.Column(db.String(255))        # resposta guardada com hash (nunca em texto puro)

    def set_senha(self, senha):
        self.senha_hash = generate_password_hash(senha)

    def checar_senha(self, senha):
        return check_password_hash(self.senha_hash, senha)

    def set_resposta(self, pergunta, resposta):
        self.pergunta_seguranca = pergunta
        self.resposta_hash = generate_password_hash(normalizar_resposta(resposta))

    def checar_resposta(self, resposta):
        if not self.resposta_hash:
            return False
        return check_password_hash(self.resposta_hash, normalizar_resposta(resposta))


class Aluno(db.Model):
    __tablename__ = 'aluno'
    id = db.Column(db.Integer, primary_key=True)
    nome = db.Column(db.String(120), nullable=False)
    matricula = db.Column(db.String(40), nullable=False)
    turma = db.Column(db.String(40))
    dono_id = db.Column(db.Integer, index=True)

    def __repr__(self):
        return self.nome


class Turma(db.Model):
    __tablename__ = 'turma'
    id = db.Column(db.Integer, primary_key=True)
    nome = db.Column(db.String(40), nullable=False)
    turno = db.Column(db.String(20))
    dono_id = db.Column(db.Integer, index=True)

    def __repr__(self):
        return self.nome


class Professor(db.Model):
    __tablename__ = 'professor'
    id = db.Column(db.Integer, primary_key=True)
    nome = db.Column(db.String(120), nullable=False)
    disciplina = db.Column(db.String(80))
    dono_id = db.Column(db.Integer, index=True)

    def __repr__(self):
        return self.nome


CATEGORIAS_LIVRO = [
    'Romance', 'Fantasia', 'Ficção científica', 'Suspense',
    'Terror', 'Biografia', 'Autoajuda', 'Conto'
]


class Fileira(db.Model):
    __tablename__ = 'fileira'
    id = db.Column(db.Integer, primary_key=True)
    codigo = db.Column(db.String(40), nullable=False)
    descricao = db.Column(db.String(160))
    dono_id = db.Column(db.Integer, index=True)

    def __repr__(self):
        return self.codigo


class Livro(db.Model):
    __tablename__ = 'livro'
    id = db.Column(db.Integer, primary_key=True)
    titulo = db.Column(db.String(160), nullable=False)
    autor = db.Column(db.String(120))
    categoria = db.Column(db.String(80))
    prateleira = db.Column(db.String(40))
    quantidade_total = db.Column(db.Integer, nullable=False, default=1)
    quantidade_disponivel = db.Column(db.Integer, nullable=False, default=1)
    dono_id = db.Column(db.Integer, index=True)


class Emprestimo(db.Model):
    __tablename__ = 'emprestimo'
    id = db.Column(db.Integer, primary_key=True)
    pessoa_tipo = db.Column(db.String(20), nullable=False)   # 'Aluno' ou 'Professor'
    pessoa_nome = db.Column(db.String(120), nullable=False)  # nome guardado na ficha
    pessoa_ref = db.Column(db.String(60))                    # matrícula ou identificação

    livro_id = db.Column(db.Integer, db.ForeignKey('livro.id'), nullable=False)
    livro = db.relationship('Livro', backref='emprestimos')

    data_emprestimo = db.Column(db.Date, nullable=False, default=date.today)
    data_devolucao_prevista = db.Column(db.Date, nullable=False)
    data_devolucao_real = db.Column(db.Date, nullable=True)

    status = db.Column(db.String(20), nullable=False, default='Ativo')  # Ativo / Devolvido / Atrasado

    funcionario_id = db.Column(db.Integer, db.ForeignKey('funcionario.id'))


# =========================================================
#  AUTENTICAÇÃO / DECORATOR
# =========================================================

PERGUNTAS_SEGURANCA = [
    'Qual o nome do seu primeiro animal de estimação?',
    'Em que cidade você nasceu?',
    'Qual o nome da sua primeira escola?',
    'Qual o seu livro favorito?',
    'Qual era o apelido que você tinha na infância?',
]

MAX_FALHAS_RECUPERACAO = 5          # tentativas erradas permitidas
BLOQUEIO_RECUPERACAO_SEGUNDOS = 600  # 10 minutos de bloqueio depois disso
TENTATIVAS_RECUPERACAO = {}          # usuario -> (falhas, bloqueado_ate)


def normalizar_resposta(texto):
    """Ignora maiúsculas, acentos e espaços extras: 'São  Paulo' == 'sao paulo'."""
    texto = unicodedata.normalize('NFKD', (texto or '').strip().lower())
    texto = ''.join(c for c in texto if not unicodedata.combining(c))
    return ' '.join(texto.split())


def recuperacao_bloqueada(usuario):
    falhas, ate = TENTATIVAS_RECUPERACAO.get(usuario, (0, 0))
    if ate > time.time():
        return True
    if ate:
        TENTATIVAS_RECUPERACAO.pop(usuario, None)
    return False


def registrar_falha_recuperacao(usuario):
    falhas, _ = TENTATIVAS_RECUPERACAO.get(usuario, (0, 0))
    falhas += 1
    if falhas >= MAX_FALHAS_RECUPERACAO:
        TENTATIVAS_RECUPERACAO[usuario] = (0, time.time() + BLOQUEIO_RECUPERACAO_SEGUNDOS)
    else:
        TENTATIVAS_RECUPERACAO[usuario] = (falhas, 0)


def login_obrigatorio(f):
    @wraps(f)
    def decorada(*args, **kwargs):
        if 'funcionario_id' not in session:
            flash('Faça login para acessar o sistema.', 'aviso')
            return redirect(url_for('login'))
        return f(*args, **kwargs)
    return decorada


def uid():
    """Id do funcionário logado (dono de todos os dados que ele vê)."""
    return session['funcionario_id']


@app.context_processor
def injetar_usuario():
    nome = session.get('funcionario_nome')
    return dict(usuario_logado=nome)


# =========================================================
#  FUNÇÕES AUXILIARES
# =========================================================

def atualizar_atrasos():
    """Monitoramento automático: marca como 'Atrasado' fichas cuja data prevista já passou."""
    hoje = date.today()
    ativos_vencidos = Emprestimo.query.filter(
        Emprestimo.status == 'Ativo',
        Emprestimo.data_devolucao_prevista < hoje
    ).all()
    for emp in ativos_vencidos:
        emp.status = 'Atrasado'
    if ativos_vencidos:
        db.session.commit()
    return ativos_vencidos


# =========================================================
#  ROTAS - LOGIN / LOGOUT
# =========================================================

@app.route('/')
def index():
    if 'funcionario_id' in session:
        return redirect(url_for('home'))
    return redirect(url_for('login'))


@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        usuario = request.form.get('usuario', '').strip()
        senha = request.form.get('senha', '')
        func = Funcionario.query.filter_by(usuario=usuario).first()
        if func and func.checar_senha(senha):
            session['funcionario_id'] = func.id
            session['funcionario_nome'] = func.nome
            flash(f'Bem-vindo(a), {func.nome}!', 'sucesso')
            return redirect(url_for('home'))
        flash('Usuário ou senha inválidos.', 'erro')
    return render_template('login.html')


@app.route('/esqueci-senha', methods=['GET', 'POST'])
def esqueci_senha():
    """Recuperação de senha por pergunta de segurança (funciona offline, sem e-mail).
    Etapa 1: informa o usuário e vê a pergunta. Etapa 2: responde e define a nova senha."""
    usuario = request.form.get('usuario', '').strip()
    pergunta = None

    if request.method == 'POST':
        func = Funcionario.query.filter_by(usuario=usuario).first() if usuario else None

        if not func or not func.pergunta_seguranca or not func.resposta_hash:
            # mesma mensagem para usuário inexistente ou sem pergunta cadastrada
            flash('Não foi possível recuperar a senha deste usuário. '
                  'Procure o responsável pelo sistema.', 'erro')
            return render_template('esqueci_senha.html', pergunta=None, usuario='')

        if recuperacao_bloqueada(usuario):
            flash('Muitas tentativas incorretas. Aguarde 10 minutos e tente novamente.', 'erro')
            return render_template('esqueci_senha.html', pergunta=None, usuario='')

        pergunta = func.pergunta_seguranca

        if request.form.get('etapa') == '2':
            resposta = request.form.get('resposta', '')
            nova = request.form.get('nova_senha', '')
            confirmar = request.form.get('confirmar_senha', '')

            if not func.checar_resposta(resposta):
                registrar_falha_recuperacao(usuario)
                flash('Resposta incorreta.', 'erro')
            elif len(nova) < 6:
                flash('A nova senha precisa ter pelo menos 6 caracteres.', 'erro')
            elif nova != confirmar:
                flash('A confirmação da senha não confere.', 'erro')
            else:
                func.set_senha(nova)
                db.session.commit()
                TENTATIVAS_RECUPERACAO.pop(usuario, None)
                flash('Senha redefinida com sucesso! Entre com a nova senha.', 'sucesso')
                return redirect(url_for('login'))

    return render_template('esqueci_senha.html', pergunta=pergunta, usuario=usuario)


@app.route('/conta', methods=['GET', 'POST'])
@login_obrigatorio
def conta():
    """Cada usuário cadastra a própria pergunta de segurança (usada no 'esqueci minha senha')."""
    func = db.session.get(Funcionario, uid())
    if request.method == 'POST':
        senha_atual = request.form.get('senha_atual', '')
        pergunta = request.form.get('pergunta', '')
        resposta = request.form.get('resposta', '')
        if not func.checar_senha(senha_atual):
            flash('Senha atual incorreta.', 'erro')
        elif pergunta not in PERGUNTAS_SEGURANCA:
            flash('Escolha uma das perguntas da lista.', 'erro')
        elif len(normalizar_resposta(resposta)) < 2:
            flash('Informe uma resposta para a pergunta.', 'erro')
        else:
            func.set_resposta(pergunta, resposta)
            db.session.commit()
            flash('Recuperação de senha configurada com sucesso!', 'sucesso')
            return redirect(url_for('home'))
    return render_template('conta.html', func=func, perguntas=PERGUNTAS_SEGURANCA)


@app.route('/logout')
def logout():
    session.clear()
    flash('Você saiu do sistema.', 'aviso')
    return redirect(url_for('login'))


# =========================================================
#  ROTA - HOME
# =========================================================

@app.route('/home')
@login_obrigatorio
def home():
    atualizar_atrasos()
    meu = uid()

    fichas = Emprestimo.query.filter(
        Emprestimo.funcionario_id == meu,
        Emprestimo.status.in_(['Ativo', 'Atrasado'])
    ).order_by(Emprestimo.data_devolucao_prevista.asc()).all()

    total_livros = db.session.query(db.func.sum(Livro.quantidade_total)) \
        .filter(Livro.dono_id == meu).scalar() or 0
    total_disponiveis = db.session.query(db.func.sum(Livro.quantidade_disponivel)) \
        .filter(Livro.dono_id == meu).scalar() or 0
    total_emprestimos_ativos = Emprestimo.query.filter_by(funcionario_id=meu, status='Ativo').count()
    total_atrasados = Emprestimo.query.filter_by(funcionario_id=meu, status='Atrasado').count()

    func = db.session.get(Funcionario, meu)

    return render_template(
        'home.html',
        sem_recuperacao=not (func and func.pergunta_seguranca),
        fichas=fichas,
        total_livros=total_livros,
        total_disponiveis=total_disponiveis,
        total_emprestimos_ativos=total_emprestimos_ativos,
        total_atrasados=total_atrasados,
        hoje=date.today()
    )


# =========================================================
#  ROTAS - FICHAS DE EMPRÉSTIMO
# =========================================================

def ler_formulario_ficha():
    """Lê e valida o formulário de ficha. Só aceita pessoas e livros do usuário logado.
    Retorna (dados, erro)."""
    meu = uid()
    pessoa_tipo = request.form.get('pessoa_tipo')
    pessoa_id = request.form.get('pessoa_id')
    livro_id = request.form.get('livro_id')
    data_txt = request.form.get('data_devolucao')

    if not (pessoa_tipo and pessoa_id and livro_id and data_txt):
        return None, 'Preencha todos os campos da ficha.'

    if pessoa_tipo == 'Aluno':
        pessoa = Aluno.query.filter_by(id=pessoa_id, dono_id=meu).first()
        pessoa_ref = pessoa.matricula if pessoa else ''
    elif pessoa_tipo == 'Professor':
        pessoa = Professor.query.filter_by(id=pessoa_id, dono_id=meu).first()
        pessoa_ref = (pessoa.disciplina or '') if pessoa else ''
    else:
        pessoa = None
    if not pessoa:
        return None, 'Pessoa não encontrada.'

    livro = Livro.query.filter_by(id=livro_id, dono_id=meu).first()
    if not livro:
        return None, 'Livro não encontrado.'

    try:
        data_prevista = datetime.strptime(data_txt, '%Y-%m-%d').date()
    except ValueError:
        return None, 'Data de devolução inválida.'

    return dict(pessoa_tipo=pessoa_tipo, pessoa=pessoa, pessoa_ref=pessoa_ref,
                livro=livro, data_prevista=data_prevista), None


def dados_formulario_ficha(ficha=None):
    """Listas usadas nos seletores do formulário (somente dados do usuário logado)."""
    meu = uid()
    alunos = Aluno.query.filter_by(dono_id=meu).order_by(Aluno.nome).all()
    professores = Professor.query.filter_by(dono_id=meu).order_by(Professor.nome).all()
    consulta = Livro.query.filter(Livro.dono_id == meu)
    if ficha:
        # na edição, o livro atual da ficha continua aparecendo mesmo sem exemplares livres
        consulta = consulta.filter((Livro.quantidade_disponivel > 0) | (Livro.id == ficha.livro_id))
    else:
        consulta = consulta.filter(Livro.quantidade_disponivel > 0)
    livros = consulta.order_by(Livro.titulo).all()
    return alunos, professores, livros


@app.route('/ficha/nova', methods=['GET', 'POST'])
@login_obrigatorio
def nova_ficha():
    if request.method == 'POST':
        dados, erro = ler_formulario_ficha()
        if erro:
            flash(erro, 'erro')
            return redirect(url_for('nova_ficha'))

        livro = dados['livro']
        if livro.quantidade_disponivel < 1:
            flash('Este livro não está disponível no momento.', 'erro')
            return redirect(url_for('nova_ficha'))

        ficha = Emprestimo(
            pessoa_tipo=dados['pessoa_tipo'],
            pessoa_nome=dados['pessoa'].nome,
            pessoa_ref=dados['pessoa_ref'],
            livro_id=livro.id,
            data_emprestimo=date.today(),
            data_devolucao_prevista=dados['data_prevista'],
            status='Ativo',
            funcionario_id=uid()
        )
        livro.quantidade_disponivel -= 1
        db.session.add(ficha)
        db.session.commit()
        flash('Ficha de empréstimo criada com sucesso!', 'sucesso')
        return redirect(url_for('home'))

    alunos, professores, livros = dados_formulario_ficha()
    prazo_sugerido = date.today() + timedelta(days=14)
    return render_template(
        'criar_ficha.html',
        ficha=None,
        pessoa_atual_id=None,
        alunos=alunos,
        professores=professores,
        livros=livros,
        prazo_sugerido=prazo_sugerido.isoformat(),
        hoje=date.today().isoformat()
    )


@app.route('/ficha/<int:ficha_id>/editar', methods=['GET', 'POST'])
@login_obrigatorio
def editar_ficha(ficha_id):
    ficha = Emprestimo.query.filter_by(id=ficha_id, funcionario_id=uid()).first_or_404()
    if ficha.status not in ('Ativo', 'Atrasado'):
        flash('Só é possível editar fichas que ainda estão em aberto.', 'erro')
        return redirect(url_for('home'))

    if request.method == 'POST':
        dados, erro = ler_formulario_ficha()
        if erro:
            flash(erro, 'erro')
            return redirect(url_for('editar_ficha', ficha_id=ficha.id))

        novo_livro = dados['livro']
        if novo_livro.id != ficha.livro_id:
            if novo_livro.quantidade_disponivel < 1:
                flash('O livro escolhido não está disponível no momento.', 'erro')
                return redirect(url_for('editar_ficha', ficha_id=ficha.id))
            # devolve o exemplar do livro antigo e reserva o do novo
            ficha.livro.quantidade_disponivel += 1
            novo_livro.quantidade_disponivel -= 1
            ficha.livro = novo_livro

        ficha.pessoa_tipo = dados['pessoa_tipo']
        ficha.pessoa_nome = dados['pessoa'].nome
        ficha.pessoa_ref = dados['pessoa_ref']
        ficha.data_devolucao_prevista = dados['data_prevista']
        ficha.status = 'Atrasado' if dados['data_prevista'] < date.today() else 'Ativo'
        db.session.commit()
        flash('Ficha de empréstimo atualizada com sucesso!', 'sucesso')
        return redirect(url_for('home'))

    alunos, professores, livros = dados_formulario_ficha(ficha)
    # descobre quem é a pessoa atual da ficha para já deixá-la selecionada
    if ficha.pessoa_tipo == 'Aluno':
        atual = Aluno.query.filter_by(dono_id=uid(), nome=ficha.pessoa_nome, matricula=ficha.pessoa_ref).first() \
            or Aluno.query.filter_by(dono_id=uid(), nome=ficha.pessoa_nome).first()
    else:
        atual = Professor.query.filter_by(dono_id=uid(), nome=ficha.pessoa_nome).first()

    return render_template(
        'criar_ficha.html',
        ficha=ficha,
        pessoa_atual_id=atual.id if atual else None,
        alunos=alunos,
        professores=professores,
        livros=livros,
        prazo_sugerido=ficha.data_devolucao_prevista.isoformat(),
        hoje=date.today().isoformat()
    )


@app.route('/ficha/<int:ficha_id>/devolver', methods=['POST'])
@login_obrigatorio
def devolver_ficha(ficha_id):
    ficha = Emprestimo.query.filter_by(id=ficha_id, funcionario_id=uid()).first_or_404()
    if ficha.status in ('Ativo', 'Atrasado'):
        ficha.status = 'Devolvido'
        ficha.data_devolucao_real = date.today()
        ficha.livro.quantidade_disponivel += 1
        db.session.commit()
        flash(f'Devolução de "{ficha.livro.titulo}" registrada.', 'sucesso')
    return redirect(url_for('home'))


@app.route('/ficha/<int:ficha_id>/deletar', methods=['POST'])
@login_obrigatorio
def deletar_ficha(ficha_id):
    ficha = Emprestimo.query.filter_by(id=ficha_id, funcionario_id=uid()).first_or_404()
    # Se a ficha ainda estava ativa/atrasada, devolve o exemplar ao acervo
    if ficha.status in ('Ativo', 'Atrasado'):
        ficha.livro.quantidade_disponivel += 1
    db.session.delete(ficha)
    db.session.commit()
    flash('Ficha de empréstimo excluída.', 'aviso')
    return redirect(url_for('home'))


# =========================================================
#  ROTAS - CADASTROS (ALUNOS, TURMAS, PROFESSORES, FUNCIONÁRIOS, LIVROS, FILEIRAS)
#  Cada usuário só enxerga e altera os cadastros que ele mesmo criou.
# =========================================================

@app.route('/cadastro')
@login_obrigatorio
def cadastro():
    meu = uid()
    aba = request.args.get('aba', 'aluno')
    return render_template(
        'cadastro.html',
        aba=aba,
        alunos=Aluno.query.filter_by(dono_id=meu).order_by(Aluno.nome).all(),
        professores=Professor.query.filter_by(dono_id=meu).order_by(Professor.nome).all(),
        funcionarios=Funcionario.query.filter_by(criado_por=meu).order_by(Funcionario.nome).all(),
        livros=Livro.query.filter_by(dono_id=meu).order_by(Livro.titulo).all(),
        categorias=CATEGORIAS_LIVRO,
        turmas=Turma.query.filter_by(dono_id=meu).order_by(Turma.nome).all(),
        fileiras=Fileira.query.filter_by(dono_id=meu).order_by(Fileira.codigo).all()
    )


@app.route('/cadastro/aluno', methods=['POST'])
@login_obrigatorio
def cadastrar_aluno():
    nome = request.form.get('nome', '').strip()
    matricula = request.form.get('matricula', '').strip()
    turma = request.form.get('turma', '').strip()
    if not nome or not matricula:
        flash('Nome e matrícula são obrigatórios.', 'erro')
    elif Aluno.query.filter_by(matricula=matricula, dono_id=uid()).first():
        flash('Já existe um aluno com essa matrícula.', 'erro')
    else:
        db.session.add(Aluno(nome=nome, matricula=matricula, turma=turma, dono_id=uid()))
        db.session.commit()
        flash('Aluno cadastrado com sucesso!', 'sucesso')
    return redirect(url_for('cadastro', aba='aluno'))


@app.route('/cadastro/turma', methods=['POST'])
@login_obrigatorio
def cadastrar_turma():
    nome = request.form.get('nome', '').strip()
    turno = request.form.get('turno', '').strip()
    if not nome:
        flash('Informe o nome da turma.', 'erro')
    elif Turma.query.filter_by(nome=nome, dono_id=uid()).first():
        flash('Já existe uma turma com esse nome.', 'erro')
    else:
        db.session.add(Turma(nome=nome, turno=turno, dono_id=uid()))
        db.session.commit()
        flash('Turma cadastrada com sucesso!', 'sucesso')
    return redirect(url_for('cadastro', aba='turma'))


@app.route('/cadastro/professor', methods=['POST'])
@login_obrigatorio
def cadastrar_professor():
    nome = request.form.get('nome', '').strip()
    disciplina = request.form.get('disciplina', '').strip()
    if not nome:
        flash('Informe o nome do professor.', 'erro')
    else:
        db.session.add(Professor(nome=nome, disciplina=disciplina, dono_id=uid()))
        db.session.commit()
        flash('Professor cadastrado com sucesso!', 'sucesso')
    return redirect(url_for('cadastro', aba='professor'))


@app.route('/cadastro/funcionario', methods=['POST'])
@login_obrigatorio
def cadastrar_funcionario():
    nome = request.form.get('nome', '').strip()
    cargo = request.form.get('cargo', '').strip() or 'Bibliotecário(a)'
    usuario = request.form.get('usuario', '').strip()
    senha = request.form.get('senha', '')
    if not (nome and usuario and senha):
        flash('Preencha nome, usuário e senha.', 'erro')
    elif Funcionario.query.filter_by(usuario=usuario).first():
        # o nome de usuário de login precisa ser único em todo o sistema
        flash('Esse nome de usuário já está em uso.', 'erro')
    else:
        novo = Funcionario(nome=nome, cargo=cargo, usuario=usuario, criado_por=uid())
        novo.set_senha(senha)
        db.session.add(novo)
        db.session.commit()
        flash('Funcionário cadastrado com sucesso! Ele terá seu próprio espaço, começando vazio.', 'sucesso')
    return redirect(url_for('cadastro', aba='funcionario'))


@app.route('/cadastro/fileira', methods=['POST'])
@login_obrigatorio
def cadastrar_fileira():
    codigo = request.form.get('codigo', '').strip()
    descricao = request.form.get('descricao', '').strip()
    if not codigo:
        flash('Informe o código da fileira.', 'erro')
    elif Fileira.query.filter_by(codigo=codigo, dono_id=uid()).first():
        flash('Já existe uma fileira com esse código.', 'erro')
    else:
        db.session.add(Fileira(codigo=codigo, descricao=descricao, dono_id=uid()))
        db.session.commit()
        flash('Fileira cadastrada com sucesso!', 'sucesso')
    return redirect(url_for('cadastro', aba='fileira'))


@app.route('/cadastro/livro', methods=['POST'])
@login_obrigatorio
def cadastrar_livro():
    titulo = request.form.get('titulo', '').strip()
    autor = request.form.get('autor', '').strip()
    categoria = request.form.get('categoria', '').strip()
    prateleira = request.form.get('prateleira', '').strip()
    try:
        quantidade = int(request.form.get('quantidade', 1))
    except ValueError:
        quantidade = 1

    if not titulo or quantidade < 1:
        flash('Informe ao menos o título e uma quantidade válida.', 'erro')
    elif categoria and categoria not in CATEGORIAS_LIVRO:
        flash('Categoria inválida.', 'erro')
    else:
        db.session.add(Livro(
            titulo=titulo, autor=autor, categoria=categoria, prateleira=prateleira,
            quantidade_total=quantidade, quantidade_disponivel=quantidade, dono_id=uid()
        ))
        db.session.commit()
        flash('Livro cadastrado com sucesso!', 'sucesso')
    return redirect(url_for('cadastro', aba='livro'))


def apagar_dados_do_usuario(usuario_id):
    """Remove tudo o que pertence a um usuário que está sendo excluído."""
    Emprestimo.query.filter_by(funcionario_id=usuario_id).delete()
    for modelo in (Aluno, Professor, Livro, Turma, Fileira):
        modelo.query.filter_by(dono_id=usuario_id).delete()


@app.route('/cadastro/<tipo>/<int:item_id>/deletar', methods=['POST'])
@login_obrigatorio
def deletar_cadastro(tipo, item_id):
    meu = uid()
    modelos = {
        'aluno': Aluno, 'professor': Professor, 'funcionario': Funcionario,
        'livro': Livro, 'turma': Turma, 'fileira': Fileira
    }
    modelo = modelos.get(tipo)
    if not modelo:
        flash('Tipo de cadastro inválido.', 'erro')
        return redirect(url_for('cadastro'))

    # só é possível excluir o que pertence ao usuário logado
    if tipo == 'funcionario':
        item = Funcionario.query.filter_by(id=item_id, criado_por=meu).first_or_404()
    else:
        item = modelo.query.filter_by(id=item_id, dono_id=meu).first_or_404()

    if tipo == 'livro' and Emprestimo.query.filter(
            Emprestimo.livro_id == item_id, Emprestimo.status.in_(['Ativo', 'Atrasado'])).first():
        flash('Não é possível excluir: há empréstimos em aberto deste livro.', 'erro')
        return redirect(url_for('cadastro', aba='livro'))

    if tipo == 'funcionario' and item.id == meu:
        flash('Você não pode excluir o próprio usuário logado.', 'erro')
        return redirect(url_for('cadastro', aba='funcionario'))

    if tipo == 'turma' and Aluno.query.filter_by(turma=item.nome, dono_id=meu).first():
        flash('Não é possível excluir: há alunos cadastrados nessa turma.', 'erro')
        return redirect(url_for('cadastro', aba='turma'))

    if tipo == 'fileira' and Livro.query.filter_by(prateleira=item.codigo, dono_id=meu).first():
        flash('Não é possível excluir: há livros cadastrados nessa fileira.', 'erro')
        return redirect(url_for('cadastro', aba='fileira'))

    if tipo == 'funcionario':
        apagar_dados_do_usuario(item.id)

    db.session.delete(item)
    db.session.commit()
    flash('Cadastro removido com sucesso.', 'aviso')
    return redirect(url_for('cadastro', aba=tipo))


# =========================================================
#  ROTAS - BUSCA E HISTÓRICO
# =========================================================

@app.route('/buscar')
@login_obrigatorio
def buscar_livros():
    termo = request.args.get('q', '').strip()
    resultados = []
    if termo:
        like = f'%{termo}%'
        resultados = Livro.query.filter(
            Livro.dono_id == uid(),
            (Livro.titulo.ilike(like)) |
            (Livro.autor.ilike(like)) |
            (Livro.categoria.ilike(like)) |
            (Livro.prateleira.ilike(like))
        ).order_by(Livro.titulo).all()
    return render_template('buscar.html', termo=termo, resultados=resultados)


@app.route('/historico/<pessoa_nome>')
@login_obrigatorio
def historico(pessoa_nome):
    fichas = Emprestimo.query.filter_by(pessoa_nome=pessoa_nome, funcionario_id=uid()).order_by(
        Emprestimo.data_emprestimo.desc()
    ).all()
    return render_template('historico.html', pessoa_nome=pessoa_nome, fichas=fichas)


# =========================================================
#  ROTA - RELATÓRIOS
# =========================================================

def dados_relatorio():
    """Reúne os números e listas usados no relatório (tela e PDF) do usuário logado."""
    atualizar_atrasos()
    meu = uid()
    mais_usados = db.session.query(
        Livro.titulo, db.func.count(Emprestimo.id).label('qtd')
    ).join(Emprestimo, Emprestimo.livro_id == Livro.id) \
     .filter(Emprestimo.funcionario_id == meu) \
     .group_by(Livro.id).order_by(db.desc('qtd')).limit(10).all()
    return dict(
        total_emprestimos=Emprestimo.query.filter_by(funcionario_id=meu).count(),
        total_devolucoes=Emprestimo.query.filter_by(funcionario_id=meu, status='Devolvido').count(),
        total_atrasados=Emprestimo.query.filter_by(funcionario_id=meu, status='Atrasado').count(),
        total_ativos=Emprestimo.query.filter_by(funcionario_id=meu, status='Ativo').count(),
        mais_usados=mais_usados,
        ultimas_fichas=Emprestimo.query.filter_by(funcionario_id=meu)
            .order_by(Emprestimo.data_emprestimo.desc()).limit(15).all()
    )


@app.route('/relatorios')
@login_obrigatorio
def relatorios():
    return render_template('relatorios.html', **dados_relatorio())


@app.route('/relatorios/pdf')
@login_obrigatorio
def relatorio_pdf():
    from reportlab.lib.pagesizes import A4
    from reportlab.lib import colors
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.lib.units import cm
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle

    d = dados_relatorio()
    estilos = getSampleStyleSheet()
    buffer = BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=A4, leftMargin=2*cm, rightMargin=2*cm,
                            topMargin=2*cm, bottomMargin=2*cm,
                            title='Relatório da Biblioteca Escolar')
    verde = colors.HexColor('#2f5d50')

    def tabela(dados, larguras):
        t = Table(dados, colWidths=larguras, repeatRows=1)
        t.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), verde),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 0), (-1, -1), 9),
            ('GRID', (0, 0), (-1, -1), 0.4, colors.HexColor('#cfcabd')),
            ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.HexColor('#f6f4ef')]),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ]))
        return t

    el = [
        Paragraph('Relatório da Biblioteca Escolar', estilos['Title']),
        Paragraph('Gerado em %s' % datetime.now().strftime('%d/%m/%Y às %H:%M'), estilos['Normal']),
        Spacer(1, 0.6*cm),
        Paragraph('Resumo geral', estilos['Heading2']),
        tabela([
            ['Total de empréstimos', 'Devoluções realizadas', 'Empréstimos ativos', 'Em atraso'],
            [d['total_emprestimos'], d['total_devolucoes'], d['total_ativos'], d['total_atrasados']],
        ], [4.25*cm]*4),
        Spacer(1, 0.5*cm),
        Paragraph('Livros mais utilizados', estilos['Heading2']),
    ]
    if d['mais_usados']:
        linhas = [['Livro', 'Vezes emprestado']] + [[t, q] for t, q in d['mais_usados']]
        el.append(tabela(linhas, [13*cm, 4*cm]))
    else:
        el.append(Paragraph('Ainda não há dados suficientes.', estilos['Normal']))

    el += [Spacer(1, 0.5*cm), Paragraph('Últimas fichas registradas', estilos['Heading2'])]
    if d['ultimas_fichas']:
        linhas = [['Pessoa', 'Livro', 'Empréstimo', 'Status']]
        for f in d['ultimas_fichas']:
            linhas.append([
                Paragraph(f.pessoa_nome, estilos['BodyText']),
                Paragraph(f.livro.titulo, estilos['BodyText']),
                f.data_emprestimo.strftime('%d/%m/%Y'),
                f.status,
            ])
        el.append(tabela(linhas, [5*cm, 6.5*cm, 3*cm, 2.5*cm]))
    else:
        el.append(Paragraph('Nenhuma ficha registrada ainda.', estilos['Normal']))

    doc.build(el)
    buffer.seek(0)
    nome = 'relatorio_biblioteca_%s.pdf' % date.today().strftime('%Y%m%d')
    return send_file(buffer, mimetype='application/pdf', as_attachment=True, download_name=nome)


# =========================================================
#  INICIALIZAÇÃO DO BANCO DE DADOS
# =========================================================

def migrar_banco():
    """Atualiza bancos criados em versões anteriores: passa a registrar o dono de cada dado.
    Tudo o que já existia fica pertencendo ao primeiro usuário (admin)."""
    from sqlalchemy import inspect, text
    import shutil

    insp = inspect(db.engine)
    existentes = set(insp.get_table_names())
    alvo = {'funcionario': 'criado_por', 'aluno': 'dono_id', 'professor': 'dono_id',
            'livro': 'dono_id', 'turma': 'dono_id', 'fileira': 'dono_id'}

    pendentes = []
    for tabela, coluna in alvo.items():
        if tabela in existentes:
            colunas = [c['name'] for c in insp.get_columns(tabela)]
            if coluna not in colunas:
                pendentes.append((tabela, coluna, colunas))
    if not pendentes:
        return

    # cópia de segurança antes de mexer no banco
    caminho_db = os.path.join(BASE_DIR, 'biblioteca.db')
    if os.path.exists(caminho_db):
        shutil.copy2(caminho_db, os.path.join(BASE_DIR, 'biblioteca_backup_antes_da_migracao.db'))

    with db.engine.begin() as conn:
        for tabela, _, _ in pendentes:
            conn.execute(text(f'CREATE TABLE {tabela}_bkp AS SELECT * FROM {tabela}'))
            conn.execute(text(f'DROP TABLE {tabela}'))

    db.create_all()

    with db.engine.begin() as conn:
        for tabela, coluna, colunas in pendentes:
            cols = ', '.join(colunas)
            conn.execute(text(f'INSERT INTO {tabela} ({cols}) SELECT {cols} FROM {tabela}_bkp'))
            if coluna == 'dono_id':
                conn.execute(text(f'UPDATE {tabela} SET dono_id = (SELECT MIN(id) FROM funcionario)'))
            conn.execute(text(f'DROP TABLE {tabela}_bkp'))
        conn.execute(text('UPDATE emprestimo SET funcionario_id = (SELECT MIN(id) FROM funcionario) '
                          'WHERE funcionario_id IS NULL'))
    print('Banco de dados atualizado: os dados antigos agora pertencem ao usuário admin.')


def adicionar_colunas_recuperacao():
    """Bancos criados antes desta versão ganham as colunas da pergunta de segurança."""
    from sqlalchemy import inspect, text
    colunas = [c['name'] for c in inspect(db.engine).get_columns('funcionario')]
    with db.engine.begin() as conn:
        if 'pergunta_seguranca' not in colunas:
            conn.execute(text('ALTER TABLE funcionario ADD COLUMN pergunta_seguranca VARCHAR(200)'))
        if 'resposta_hash' not in colunas:
            conn.execute(text('ALTER TABLE funcionario ADD COLUMN resposta_hash VARCHAR(255)'))


def inicializar_banco():
    with app.app_context():
        migrar_banco()
        db.create_all()
        adicionar_colunas_recuperacao()
        if Funcionario.query.count() == 0:
            admin = Funcionario(nome='Administrador(a)', cargo='Bibliotecário(a) Chefe', usuario='admin')
            admin.set_senha('admin123')
            db.session.add(admin)
            db.session.commit()
            print('=' * 60)
            print('Usuário padrão criado -> usuário: admin | senha: admin123')
            print('IMPORTANTE: troque essa senha após o primeiro acesso.')
            print('=' * 60)


if __name__ == '__main__':
    inicializar_banco()
    app.run(debug=True, host='0.0.0.0', port=5000)
