import os
from datetime import datetime, timezone
from uuid import uuid4

from flask import Flask, abort, flash, redirect, render_template, request, url_for
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from flask_login import LoginManager, UserMixin, current_user, login_required, login_user, logout_user
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy.exc import SQLAlchemyError
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename


app = Flask(__name__)
app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY") or os.urandom(32)

database_url = os.environ.get("DATABASE_URL", "sqlite:///database.db")
if database_url.startswith("postgres://"):
    database_url = database_url.replace("postgres://", "postgresql://", 1)

app.config["SQLALCHEMY_DATABASE_URI"] = database_url
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
app.config["SQLALCHEMY_ENGINE_OPTIONS"] = {"pool_pre_ping": True}
app.config["MAX_CONTENT_LENGTH"] = 5 * 1024 * 1024
app.config["UPLOAD_FOLDER"] = os.path.join(app.static_folder, "uploads")
app.config["ALLOWED_EXTENSIONS"] = {"png", "jpg", "jpeg", "gif", "webp"}

db = SQLAlchemy(app)
limiter = Limiter(
    get_remote_address,
    app=app,
    default_limits=["200 per day", "50 per hour"],
    storage_uri=os.environ.get("RATELIMIT_STORAGE_URI", "memory://"),
)

comment_likes = db.Table(
    "comment_likes",
    db.Column("user_id", db.Integer, db.ForeignKey("user.id"), primary_key=True),
    db.Column("comment_id", db.Integer, db.ForeignKey("comment.id"), primary_key=True),
)


class User(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(150), unique=True, nullable=False)
    email = db.Column(db.String(150), unique=True, nullable=False)
    password = db.Column(db.String(256), nullable=False)
    points = db.Column(db.Integer, default=0, nullable=False)
    questions = db.relationship("Question", backref="author", lazy=True)
    comments = db.relationship("Comment", backref="author", lazy=True)
    liked_comments = db.relationship(
        "Comment",
        secondary=comment_likes,
        back_populates="likes",
        lazy="select",
    )


class Question(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(200), nullable=False)
    content = db.Column(db.Text, nullable=False)
    q_type = db.Column(db.String(50), default="Müzakirə", nullable=False)
    category = db.Column(db.String(50), default="Ümumi", nullable=False)
    created_at = db.Column(
        db.DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    comments = db.relationship(
        "Comment",
        backref="question",
        cascade="all, delete-orphan",
        lazy=True,
    )


class Comment(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    content = db.Column(db.Text, nullable=False)
    image_file = db.Column(db.String(255))
    is_pinned = db.Column(db.Boolean, default=False, nullable=False)
    created_at = db.Column(
        db.DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )
    question_id = db.Column(db.Integer, db.ForeignKey("question.id"), nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    likes = db.relationship(
        "User",
        secondary=comment_likes,
        back_populates="liked_comments",
        lazy="select",
    )


with app.app_context():
    db.create_all()


login_manager = LoginManager()
login_manager.init_app(app)
login_manager.login_view = "login"


@login_manager.user_loader
def load_user(user_id):
    return db.session.get(User, int(user_id))


@app.context_processor
def inject_datetime():
    return {"datetime": datetime}


def save_upload(file_storage):
    if not file_storage or not file_storage.filename:
        return None

    filename = secure_filename(file_storage.filename)
    if "." not in filename:
        raise ValueError("Unsupported file type.")

    extension = filename.rsplit(".", 1)[1].lower()
    if extension not in app.config["ALLOWED_EXTENSIONS"]:
        raise ValueError("Unsupported file type.")

    os.makedirs(app.config["UPLOAD_FOLDER"], exist_ok=True)
    saved_filename = f"{uuid4().hex}.{extension}"
    file_storage.save(os.path.join(app.config["UPLOAD_FOLDER"], saved_filename))
    return saved_filename


def render_olympiad():
    questions = Question.query.order_by(Question.created_at.desc()).all()
    return render_template("olympiad.html", questions=questions)


@app.route("/")
def home():
    total_users = User.query.count()
    total_q = Question.query.count()
    questions = Question.query.order_by(Question.created_at.desc()).limit(10).all()
    top_users = User.query.order_by(User.points.desc()).limit(5).all()

    return render_template(
        "index.html",
        total_users=total_users,
        total_q=total_q,
        questions=questions,
        top_users=top_users,
    )


@app.route("/olympiad", methods=["GET", "POST"])
def olympiad():
    if request.method == "POST":
        if not current_user.is_authenticated:
            flash("Paylaşım etmək üçün hesaba daxil olun.", "warning")
            return redirect(url_for("login"))

        title = request.form.get("title", "").strip()
        content = request.form.get("content", "").strip()
        if not title or not content:
            flash("Mövzu başlığı və mətn boş ola bilməz.", "danger")
            return render_olympiad()

        question = Question(
            title=title,
            content=content,
            q_type=request.form.get("q_type", "Müzakirə"),
            category=request.form.get("category", "Ümumi"),
            user_id=current_user.id,
        )
        db.session.add(question)
        try:
            db.session.commit()
        except SQLAlchemyError:
            db.session.rollback()
            flash("Paylaşım saxlanarkən verilənlər bazası xətası baş verdi.", "danger")
            return render_olympiad()

        flash("Paylaşım uğurla əlavə edildi.", "success")
        return redirect(url_for("olympiad"))

    return render_olympiad()


@app.route("/leaderboard")
def leaderboard():
    top_users = User.query.order_by(User.points.desc(), User.id.asc()).all()
    return render_template("leaderboard.html", top_users=top_users)


@app.route("/login", methods=["GET", "POST"])
@limiter.limit("10 per minute")
def login():
    if current_user.is_authenticated:
        return redirect(url_for("home"))

    if request.method == "POST":
        login_input = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        user = User.query.filter(
            (User.username == login_input) | (User.email == login_input)
        ).first()

        valid_password = False
        if user and password:
            try:
                valid_password = check_password_hash(user.password, password)
            except ValueError:
                valid_password = False

        if valid_password:
            login_user(user)
            flash("Müvəffəqiyyətlə daxil oldunuz!", "success")
            return redirect(url_for("home"))

        flash("İstifadəçi adı/E-poçt və ya şifrə yanlışdır!", "danger")

    return render_template("login.html")


@app.route("/register", methods=["GET", "POST"])
@limiter.limit("5 per minute")
def register():
    if current_user.is_authenticated:
        return redirect(url_for("home"))

    if request.method == "POST":
        username = request.form.get("username", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")

        if not username or not email or not password:
            flash("Bütün sahələr doldurulmalıdır.", "danger")
            return render_template("register.html")

        if User.query.filter_by(email=email).first():
            flash("Bu e-poçt ünvanı artıq qeydiyyatdan keçib!", "warning")
            return redirect(url_for("register"))

        if User.query.filter_by(username=username).first():
            flash("Bu istifadəçi adı artıq götürülüb!", "warning")
            return redirect(url_for("register"))

        new_user = User(
            username=username,
            email=email,
            password=generate_password_hash(password),
            points=0,
        )
        db.session.add(new_user)
        try:
            db.session.commit()
        except SQLAlchemyError:
            db.session.rollback()
            flash("Qeydiyyat tamamlanarkən verilənlər bazası xətası baş verdi.", "danger")
            return render_template("register.html")

        flash("Qeydiyyat uğurla tamamlandı! İndi daxil ola bilərsiniz.", "success")
        return redirect(url_for("login"))

    return render_template("register.html")


@app.route("/logout")
@login_required
def logout():
    logout_user()
    flash("Hesabdan çıxış edildi.", "info")
    return redirect(url_for("home"))


@app.route("/feedback", methods=["GET", "POST"])
def feedback():
    return render_template("feedback.html")


@app.route("/instructions")
def instructions():
    return render_template("instructions.html")


@app.route("/forgot_password", methods=["GET", "POST"])
def forgot_password():
    if request.method == "POST":
        flash(
            "Şifrə bərpası üçün e-poçt göndərmə konfiqurasiyası mövcud deyil.",
            "warning",
        )
    return render_template("forgot_password.html")


@app.route("/reset_password", methods=["GET", "POST"])
def reset_password():
    if request.method == "POST":
        flash("Şifrəni yeniləmək üçün etibarlı bərpa linki tələb olunur.", "warning")
    return render_template("reset_password.html")


@app.route("/admin")
@login_required
def admin():
    admin_emails = {
        email.strip().lower()
        for email in os.environ.get("ADMIN_EMAILS", "").split(",")
        if email.strip()
    }
    if current_user.email.lower() not in admin_emails:
        abort(403)

    users = User.query.order_by(User.id.asc()).all()
    return render_template("admin.html", users=users)


@app.route("/question/<int:q_id>", methods=["GET", "POST"])
def question_detail(q_id):
    question = db.session.get(Question, q_id)
    if question is None:
        abort(404)

    if request.method == "POST":
        if not current_user.is_authenticated:
            flash("Rəy yazmaq üçün hesaba daxil olun.", "warning")
            return redirect(url_for("login"))

        content = request.form.get("content", "").strip()
        if not content:
            flash("Rəy məzmunu boş ola bilməz.", "danger")
            return render_template(
                "question_detail.html",
                question=question,
                comments=question.comments,
            )

        try:
            image_file = save_upload(request.files.get("image"))
        except ValueError:
            flash("Yalnız PNG, JPG, JPEG, GIF və ya WEBP şəkli yükləyə bilərsiniz.", "danger")
            return render_template(
                "question_detail.html",
                question=question,
                comments=question.comments,
            )
        except OSError:
            flash("Şəkil yüklənərkən fayl sistemi xətası baş verdi.", "danger")
            return render_template(
                "question_detail.html",
                question=question,
                comments=question.comments,
            )

        comment = Comment(
            content=content,
            image_file=image_file,
            question_id=question.id,
            user_id=current_user.id,
        )
        current_user.points += 5
        db.session.add(comment)
        try:
            db.session.commit()
        except SQLAlchemyError:
            db.session.rollback()
            flash("Rəy saxlanarkən verilənlər bazası xətası baş verdi.", "danger")
            return render_template(
                "question_detail.html",
                question=question,
                comments=question.comments,
            )

        flash("Rəy uğurla əlavə edildi. +5 xal qazandınız!", "success")
        return redirect(url_for("question_detail", q_id=question.id))

    comments = Comment.query.filter_by(question_id=question.id).order_by(
        Comment.created_at.asc()
    ).all()
    return render_template(
        "question_detail.html",
        question=question,
        comments=comments,
    )


@app.route("/comment/<int:c_id>/like")
@login_required
def like_comment(c_id):
    comment = db.session.get(Comment, c_id)
    if comment is None:
        abort(404)

    if current_user in comment.likes:
        comment.likes.remove(current_user)
    else:
        comment.likes.append(current_user)

    try:
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        flash("Bəyənmə yenilənərkən verilənlər bazası xətası baş verdi.", "danger")
        return redirect(url_for("question_detail", q_id=comment.question_id))

    return redirect(url_for("question_detail", q_id=comment.question_id))


@app.route("/comment/<int:c_id>/pin")
@login_required
def pin_comment(c_id):
    comment = db.session.get(Comment, c_id)
    if comment is None:
        abort(404)
    if comment.question.user_id != current_user.id:
        abort(403)

    comment.is_pinned = not comment.is_pinned
    try:
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        flash("Rəyin pin vəziyyəti yenilənərkən verilənlər bazası xətası baş verdi.", "danger")

    return redirect(url_for("question_detail", q_id=comment.question_id))


if __name__ == "__main__":
    app.run(debug=os.environ.get("FLASK_DEBUG") == "1")
