import re
import base64
from io import BytesIO, StringIO
from typing import Optional
import openpyxl
from openpyxl.utils.datetime import from_excel
import csv
from datetime import datetime
import json
from typing import Optional, List, Any

def base64_to_excel(data_url: str) -> Optional[BytesIO|None]:
    base64string = None
    # xlsx
    regex = r"^data:(?P<media_type>application/vnd.openxmlformats-officedocument.spreadsheetml.sheet);base64,(?P<data>.+)$"
    match = re.match(regex, data_url)
    if match is not None:
        base64string = match.group('data')
    else:
        # xls
        regex = r"^data:(?P<media_type>application/vnd.ms-excel);base64,(?P<data>.+)$"
        match = re.match(regex, data_url)
        if match is not None:
            base64string = match.group('data')
    if base64string is None:
        return None

    bytes_data = base64.b64decode(base64string)
    return BytesIO(bytes_data)

DATETIME_FORMAT = '%Y-%m-%d %H:%M:%S'

def excel_to_csv(excel_data: BytesIO, sheet_name: Optional[int|str|None]) -> str:
    workbook = openpyxl.load_workbook(excel_data, data_only=True, read_only=False)
    sheet = None
    if sheet_name is None:
        sheet = workbook.active
    else:
        sheet = workbook[sheet_name]
    if sheet is None:
        return ''
    csv_output = StringIO()
    csv_writer = csv.writer(csv_output)
    for row in sheet.iter_rows():
        formatted_row = []
        for cell in row:
            if type(cell.value) is datetime:
                formatted_cell = cell.value.strftime(DATETIME_FORMAT)
            elif cell._style is not None and type(cell.value) is int and cell._style[3] == 56:
                formatted_cell = from_excel(cell.value).strftime(DATETIME_FORMAT)
            else:
                formatted_cell = cell.value
            formatted_row.append(formatted_cell)
        csv_writer.writerow(formatted_row)
    csv_string = csv_output.getvalue()
    csv_output.close()
    return csv_string

def base64_to_excel_to_csv(data_url: str) -> str:
    excel_data = base64_to_excel(data_url)
    workbook = openpyxl.load_workbook(excel_data, data_only=True, read_only=False)
    sheet_names = workbook.sheetnames
    if (len(sheet_names) < 2):
        return excel_to_csv(excel_data)
    all_sheet_str = ''
    for sheet_name in sheet_names:
        all_sheet_str += '### %s\n%s\n\n' % (sheet_name, excel_to_csv(excel_data, sheet_name,))
    return all_sheet_str

def json_to_markdown(json_data):
    markdown_output = ''
    for key, value in json_data.items():
        if isinstance(value, dict):
            markdown_output += f'## {key}\n\n'
            markdown_output += json_to_markdown(value)  # 再帰的に処理
        elif isinstance(value, list):
            markdown_output += f'## {key}\n\n'
            for item in value:
                if isinstance(item, dict):
                    markdown_output += json_to_markdown(item)
                else:
                    markdown_output += '"- {item}\n'
        else:
            markdown_output += f'- **{key}**: {value}\n'
    return markdown_output

def normalize_message_segments(value: Any, *, logger, role: str, log_ref: Optional[str] = None) -> List[str]:
    if isinstance(value, list):
        segments = value
    elif value is None:
        segments = []
    else:
        segments = [value]

    normalized: List[str] = []
    dropped = 0

    for segment in segments:
        if segment is None:
            dropped += 1
            continue
        if isinstance(segment, str):
            normalized.append(segment)
            continue
        if isinstance(segment, (list, tuple)):
            flattened = ''.join(str(part) for part in segment if part is not None)
            if flattened:
                normalized.append(flattened)
            else:
                dropped += 1
            continue
        if isinstance(segment, (dict, set)):
            try:
                normalized.append(json.dumps(segment, ensure_ascii=False))
            except (TypeError, ValueError):
                normalized.append(str(segment))
            continue
        normalized.append(str(segment))

    if dropped:
        if log_ref:
            logger.warning(
                'log_normalize: dropped %d empty or null segment(s) role=%s ref=%s',
                dropped,
                role,
                log_ref,
            )
        else:
            logger.warning(
                'log_normalize: dropped %d empty or null segment(s) role=%s',
                dropped,
                role,
            )

    if not normalized:
        # Ensure downstream consumers never see an empty list.
        normalized = ['']

    return normalized
