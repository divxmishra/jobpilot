"""Free learning resources for skill gaps (spec Part 17): official documentation and free official courses only.
Skills without a curated official source get no link rather than a generic or guessed one."""
from __future__ import annotations

OFFICIAL = {
    "python": ("Python tutorial (python.org)", "https://docs.python.org/3/tutorial/"),
    "sql": ("PostgreSQL tutorial (postgresql.org)", "https://www.postgresql.org/docs/current/tutorial.html"),
    "postgresql": ("PostgreSQL tutorial (postgresql.org)", "https://www.postgresql.org/docs/current/tutorial.html"),
    "mysql": ("MySQL documentation (dev.mysql.com)", "https://dev.mysql.com/doc/"),
    "javascript": ("JavaScript Guide (MDN)", "https://developer.mozilla.org/en-US/docs/Web/JavaScript/Guide"),
    "typescript": ("TypeScript handbook", "https://www.typescriptlang.org/docs/"),
    "html": ("HTML reference (MDN)", "https://developer.mozilla.org/en-US/docs/Web/HTML"),
    "css": ("CSS reference (MDN)", "https://developer.mozilla.org/en-US/docs/Web/CSS"),
    "react": ("Learn React (react.dev)", "https://react.dev/learn"),
    "node.js": ("Learn Node.js (nodejs.org)", "https://nodejs.org/en/learn"),
    "django": ("Django tutorial", "https://docs.djangoproject.com/en/stable/intro/tutorial01/"),
    "flask": ("Flask tutorial", "https://flask.palletsprojects.com/en/stable/tutorial/"),
    "fastapi": ("FastAPI tutorial", "https://fastapi.tiangolo.com/tutorial/"),
    "docker": ("Docker: Get started", "https://docs.docker.com/get-started/"),
    "kubernetes": ("Kubernetes basics tutorial", "https://kubernetes.io/docs/tutorials/kubernetes-basics/"),
    "git": ("Pro Git book (free)", "https://git-scm.com/book/en/v2"),
    "aws": ("AWS documentation", "https://docs.aws.amazon.com/"),
    "azure": ("Microsoft Learn: Azure training (free)", "https://learn.microsoft.com/en-us/training/azure/"),
    "gcp": ("Google Cloud documentation", "https://cloud.google.com/docs"),
    "java": ("Learn Java (dev.java)", "https://dev.java/learn/"),
    "kotlin": ("Kotlin: Get started", "https://kotlinlang.org/docs/getting-started.html"),
    "go": ("A Tour of Go", "https://go.dev/tour/"),
    "rust": ("The Rust Programming Language (free book)", "https://doc.rust-lang.org/book/"),
    "c#": ("C# documentation (Microsoft Learn)", "https://learn.microsoft.com/en-us/dotnet/csharp/"),
    "pandas": ("pandas: Getting started", "https://pandas.pydata.org/docs/getting_started/index.html"),
    "numpy": ("NumPy: Learn", "https://numpy.org/learn/"),
    "scikit-learn": ("scikit-learn tutorials", "https://scikit-learn.org/stable/tutorial/index.html"),
    "pytorch": ("PyTorch tutorials", "https://pytorch.org/tutorials/"),
    "tensorflow": ("TensorFlow tutorials", "https://www.tensorflow.org/tutorials"),
    "machine learning": ("Google Machine Learning Crash Course (free)", "https://developers.google.com/machine-learning/crash-course"),
    "power bi": ("Microsoft Learn: Power BI training (free)", "https://learn.microsoft.com/en-us/training/powerplatform/power-bi"),
    "tableau": ("Tableau free training", "https://www.tableau.com/learn/training"),
    "redis": ("Redis documentation", "https://redis.io/docs/latest/"),
    "mongodb": ("MongoDB University (free)", "https://learn.mongodb.com/"),
    "graphql": ("Learn GraphQL (graphql.org)", "https://graphql.org/learn/"),
    "terraform": ("Terraform tutorials (HashiCorp)", "https://developer.hashicorp.com/terraform/tutorials"),
    "kafka": ("Apache Kafka documentation", "https://kafka.apache.org/documentation/"),
    "spark": ("Apache Spark quick start", "https://spark.apache.org/docs/latest/quick-start.html"),
    "angular": ("Angular tutorials (angular.dev)", "https://angular.dev/tutorials"),
    "vue": ("Vue.js guide", "https://vuejs.org/guide/introduction.html"),
    "next.js": ("Learn Next.js", "https://nextjs.org/learn"),
    "spring boot": ("Spring guides", "https://spring.io/guides"),
    "flutter": ("Flutter: Get started", "https://docs.flutter.dev/get-started"),
    "swift": ("Swift: Getting started", "https://www.swift.org/getting-started/"),
    "android": ("Android Developers courses (free)", "https://developer.android.com/courses"),
    "github actions": ("GitHub Actions documentation", "https://docs.github.com/en/actions"),
    "ci/cd": ("GitHub Actions documentation", "https://docs.github.com/en/actions"),
    "jenkins": ("Jenkins tutorials", "https://www.jenkins.io/doc/tutorials/"),
}
ALIASES = {"nodejs": "node.js", "node": "node.js", "postgres": "postgresql", "golang": "go", "sklearn": "scikit-learn",
           "google cloud": "gcp", "amazon web services": "aws", "ml": "machine learning", "spring": "spring boot",
           "vue.js": "vue", "nextjs": "next.js", "k8s": "kubernetes", "csharp": "c#"}


def resources_for(skill: str) -> list[dict]:
    k = (skill or "").strip().lower()
    k = ALIASES.get(k, k)
    hit = OFFICIAL.get(k)
    return [{"title": hit[0], "url": hit[1], "free": True, "kind": "official"}] if hit else []
