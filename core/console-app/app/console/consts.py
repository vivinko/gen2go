CONFIG_ITEMS = {
    'save_generation_log': {
        'label': '生成ログを保存する',
        'type': 'checkbox',
        'default': '1',
        'charge_plan': ['ALL'],
    },
    'experimental_mode': {
        'label': '実験モード',
        'type': 'checkbox',
        'default': '0',
        'charge_plan': ['OWNER', 'PAID', 'PAID_BUSINESS', 'CUSTOM'],
    },
    'default_chat_prompt': {
        'label': 'デフォルトチャット',
        'type': 'select',
        'default': '',
        'choices': 'my_chat_prompt',
        'charge_plan': ['ALL'],
    },
    'chat_sidebar_days': {
        'label': 'ナレッジチャットの履歴表示日数',
        'type': 'number',
        'default': '7',
        'charge_plan': ['ALL'],
    },
    'ks_image_recognize_prompt': {
        'label': 'ナレッジ登録時の画像認識用プロンプト（デフォルト）',
        'type': 'select',
        'default': '',
        'choices': 'my_image_prompt',
        'charge_plan': ['ALL'],
    },
    'openai_api_key': {
        'label': 'OPEN AI APIキー',
        'type': 'text',
        'default': '',
        'charge_plan': ['OWNER', 'SELF_KEY'],
        'saas_only': True,
    },
    'azure_openai_api_key': {
        'label': 'Azure OPEN AI APIキー',
        'type': 'text',
        'default': '',
        'charge_plan': ['OWNER', 'SELF_KEY'],
        'saas_only': True,
    },
    'azure_openai_endpoint': {
        'label': 'Azure OPEN AI エンドポイント',
        'type': 'text',
        'default': '',
        'charge_plan': ['OWNER', 'SELF_KEY'],
        'saas_only': True,
    },
    'azure_openai_deployment_name': {
        'label': 'Azure OPEN AI デプロイメント名',
        'type': 'text',
        'default': '',
        'charge_plan': ['OWNER', 'SELF_KEY'],
        'saas_only': True,
    },
    'google_api_key': {
        'label': 'Google Generative AI APIキー',
        'type': 'text',
        'default': '',
        'charge_plan': ['OWNER', 'SELF_KEY'],
        'saas_only': True,
    },
    'anthoropic_api_key': {
        'label': 'Anthoropic APIキー',
        'type': 'text',
        'default': '',
        'charge_plan': ['OWNER', 'SELF_KEY'],
        'saas_only': True,
    },
}

USER_CONFIG_ITEMS = {
    'default_group': {
        'label': 'デフォルトグループ',
        'type': 'select',
        'default': '',
        'choices': 'my_groups',
    }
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

USE_AI_APP = [
    ('', '使用しない'),
    ('AUTOFORM', '標準モード'),
    ('TEXT', 'シンプルモード'),
]

SESSION_RAG_MODE = [
    ('latest', '最新のユーザー発話で検索する（latest）'),
    ('window', '直近の会話履歴で検索する（window）'),
    ('all', 'すべてのユーザー発話で検索する（all）'),
]

METADATA_FILTER_MODE = [
    ('none', '使用しない（none）'),
    ('basic', 'ナレッジ名とCSVのID項目のみ使用する（basic）'),
    ('all', 'すべてのメタデータを使用する（all）'),
]

MCP_CLIENT_PARAM_CONFIG = (
    {
        'key': 'timeout',
        'field_type': 'integer',
        'label': 'タイムアウト (秒)',
        'help_text': '秒単位で指定してください。空欄の場合は未設定になります。',
        'kwargs': {
            'required': False,
            'min_value': 0,
        },
    },
    {
        'key': 'sse_read_timeout',
        'field_type': 'integer',
        'label': 'SSE読み取りタイムアウト (秒)',
        'help_text': '秒単位で指定してください。空欄の場合は未設定になります。',
        'kwargs': {
            'required': False,
            'min_value': 0,
        },
    },
    {
        'key': 'access_token',
        'field_type': 'char',
        'label': 'アクセストークン',
        'help_text': '必要な場合のみ指定してください。',
        'kwargs': {
            'required': False,
        },
    },
    {
        'key': 'headers',
        'field_type': 'char',
        'label': 'HTTPヘッダ (JSON)',
        'help_text': 'JSONオブジェクト形式で指定してください。',
        'kwargs': {
            'required': False,
        },
        'widget': {
            'type': 'textarea',
            'attrs': {
                'rows': 4,
            },
        },
        'validators': ['json_object'],
    },
)

# バッチジョブ: プラン別に許可する頻度
BATCH_JOB_ALLOWED_FREQUENCIES = {
    'NO_CHARGE_PLAN': ['weekly'],                 # 週1まで
    'PAID': ['weekly', 'daily'],                  # 週/日
    'PAID_BUSINESS': ['weekly', 'daily', 'monthly'],  # 週/日/月
    'CUSTOM': ['weekly', 'daily', 'monthly'],
    'OWNER': ['weekly', 'daily', 'monthly'],
}

MCP_CLIENT_PARAM_KEYS = tuple(param['key'] for param in MCP_CLIENT_PARAM_CONFIG)
MCP_CLIENT_JSON_FIELDS = tuple(
    param['key'] for param in MCP_CLIENT_PARAM_CONFIG if 'json_object' in param.get('validators', [])
)

MCP_CLIENT_PARAM_CONFIG_MAP = {param['key']: param for param in MCP_CLIENT_PARAM_CONFIG}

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
