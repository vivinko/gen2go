from django.conf import settings

class AppException(Exception):
    def __str__(self):
        return f"{settings.APP_NAME}のエラーが発生しました。管理者に連絡してください。"

class AppsUserNoGroupException(AppException):
    def __str__(self):
        return f"{settings.APP_NAME} Appsのユーザーがグループに所属していません。グループの管理者に依頼して、グループに参加してください。"
