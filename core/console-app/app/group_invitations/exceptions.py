class AlreadyInvited(Exception):
    """User has a valid, pending invitation"""
    pass


class AlreadyAccepted(Exception):
    """User has already accepted an invitation"""
    pass


class UserRegisteredEmail(Exception):
    """This email is already registered by a site user"""
    pass


class InvitationNotFound(Exception):
    def __str__(self):
        return "招待が見つかりません。"


class UserEmailNotFound(Exception):
    def __str__(self):
        return "ユーザーが見つかりません。"


class UserNotMatch(Exception):
    def __str__(self):
        return "招待されたメールアドレスでログインしてください。"
