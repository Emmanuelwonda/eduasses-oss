"""EduAssess OSS: open-source AI assessment and gradebook toolkit."""

__version__ = "0.1.0"

from .ai import CommentWorkflow, MockProvider, OpenAICompatibleProvider
from .gradebook import class_summary, grade_for, rank_students, weighted_total
from .models import EXAMPLE_BANDS, GradeBand, GradingConfig, Student, SubjectScore

__all__ = [
    "__version__", "CommentWorkflow", "MockProvider", "OpenAICompatibleProvider",
    "class_summary", "grade_for", "rank_students", "weighted_total",
    "EXAMPLE_BANDS", "GradeBand", "GradingConfig", "Student", "SubjectScore",
]
