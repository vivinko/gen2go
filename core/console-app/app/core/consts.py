# ブランド名・会社情報・外部リンクは環境変数で設定する（redplum/settings.pyの「ブランド・運営者情報」）。

USER_CONFIG_ITEMS = {
}

STATUS_BADGE = {
    'NEW': {
        'cls': 'bg-orange',
        'label': '新規'
    },
    'SUCCESS': {
        'cls': 'bg-success',
        'label': '成功'
    },
    'ERROR': {
        'cls': 'bg-danger',
        'label': 'エラー'
    },
    'ENABLED': {
        'cls': 'bg-success',
        'label': '有効'
    },
    'PENDING': {
        'cls': 'bg-secondary',
        'label': '処理待ち'
    },
    'PROCESSING': {
        'cls': 'bg-primary',
        'label': '処理中'
    },
    'DELETE_PENDING': {
        'cls': 'bg-warning',
        'label': '削除待ち'
    },
    'DELETED': {
        'cls': 'bg-light',
        'label': '削除済み'
    },
}

SUPPORT_FILE_TYPES = {
    'text/csv': 'csv',
    'application/pdf': 'pdf',
    'application/vnd.openxmlformats-officedocument.presentationml.presentation': 'pptx',
    'application/vnd.openxmlformats-officedocument.wordprocessingml.document': 'docx',
}

PREFECTURES = [
    ('00', '未選択'),
    ('01', '北海道'),
    ('02', '青森県'),
    ('03', '岩手県'),
    ('04', '宮城県'),
    ('05', '秋田県'),
    ('06', '山形県'),
    ('07', '福島県'),
    ('08', '茨城県'),
    ('09', '栃木県'),
    ('10', '群馬県'),
    ('11', '埼玉県'),
    ('12', '千葉県'),
    ('13', '東京都'),
    ('14', '神奈川県'),
    ('15', '新潟県'),
    ('16', '富山県'),
    ('17', '石川県'),
    ('18', '福井県'),
    ('19', '山梨県'),
    ('20', '長野県'),
    ('21', '岐阜県'),
    ('22', '静岡県'),
    ('23', '愛知県'),
    ('24', '三重県'),
    ('25', '滋賀県'),
    ('26', '京都府'),
    ('27', '大阪府'),
    ('28', '兵庫県'),
    ('29', '奈良県'),
    ('30', '和歌山県'),
    ('31', '鳥取県'),
    ('32', '島根県'),
    ('33', '岡山県'),
    ('34', '広島県'),
    ('35', '山口県'),
    ('36', '徳島県'),
    ('37', '香川県'),
    ('38', '愛媛県'),
    ('39', '高知県'),
    ('40', '福岡県'),
    ('41', '佐賀県'),
    ('42', '長崎県'),
    ('43', '熊本県'),
    ('44', '大分県'),
    ('45', '宮崎県'),
    ('46', '鹿児島県'),
    ('47', '沖縄県')
]