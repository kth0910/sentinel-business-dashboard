// Formula function reference shown in the formula editor.
export interface FormulaDocExample { input: string; output: string | null }
export interface FormulaFunctionDoc { name: string; syntax: string[]; description: string; examples: FormulaDocExample[] }
export interface FormulaBuiltinDoc { symbol: string; type: string; description: string; examples: FormulaDocExample[] }

export const FUNCTION_DOCS: Record<string, FormulaFunctionDoc> = {
 "if": {
  "name": "if",
  "syntax": [
   "if(condition, ifTrue, ifFalse)",
   "condition.if(ifTrue, ifFalse)"
  ],
  "description": "조건이 참이면 한 값을, 거짓이면 다른 값을 고릅니다.",
  "examples": [
   {
    "input": "if(true, 1, 2)",
    "output": "1"
   },
   {
    "input": "if(false, 1, 2)",
    "output": "2"
   },
   {
    "input": "prop(\"Checked\") == true ? \"Complete\" : \"Incomplete\"",
    "output": null
   },
   {
    "input": "true.if(1, 2)",
    "output": "1"
   },
   {
    "input": "false.if(1, 2)",
    "output": "2"
   }
  ]
 },
 "ifs": {
  "name": "ifs",
  "syntax": [
   "ifs(condition, ifTrue, condition2, ifTrue2, ..., else)",
   "condition.ifs(ifTrue, condition2, ifTrue2, ..., else)"
  ],
  "description": "조건을 차례로 확인해 처음 맞는 조건의 값을 내고, 모두 아니면 마지막 기본값을 냅니다.",
  "examples": [
   {
    "input": "ifs(true, 1, true, 2, 3)",
    "output": "1"
   },
   {
    "input": "ifs(false, 1, false, 2, 3)",
    "output": "3"
   },
   {
    "input": "true.ifs(1, true, 2, 3)",
    "output": "1"
   },
   {
    "input": "false.ifs(1, false, 2, 3)",
    "output": "3"
   }
  ]
 },
 "and": {
  "name": "and",
  "syntax": [
   "and(boolean, boolean, ...)",
   "boolean.and(boolean, ...)"
  ],
  "description": "주어진 조건이 모두 참인지 확인합니다.",
  "examples": [
   {
    "input": "and(true, true, true)",
    "output": "true"
   },
   {
    "input": "and(3 > 2, 2 < 3)",
    "output": "false"
   },
   {
    "input": "true.and(true, true)",
    "output": "true"
   },
   {
    "input": "(3 > 2).and(2 < 3)",
    "output": "false"
   }
  ]
 },
 "or": {
  "name": "or",
  "syntax": [
   "or(boolean, boolean, ...)",
   "boolean.or(boolean, ...)"
  ],
  "description": "주어진 조건 중 하나라도 참인지 확인합니다.",
  "examples": [
   {
    "input": "or(true, false, false)",
    "output": "true"
   },
   {
    "input": "or(3 > 2, 2 < 3)",
    "output": "true"
   },
   {
    "input": "true.or(false, false)",
    "output": "true"
   },
   {
    "input": "(3 > 2).or(2 < 3)",
    "output": "true"
   }
  ]
 },
 "not": {
  "name": "not",
  "syntax": [
   "not(boolean)",
   "boolean.not()"
  ],
  "description": "불리언 결과를 반대로 바꿉니다.",
  "examples": [
   {
    "input": "not(true)",
    "output": "false"
   },
   {
    "input": "not(2 > 3)",
    "output": "true"
   },
   {
    "input": "true.not()",
    "output": "false"
   },
   {
    "input": "(2 > 3).not()",
    "output": "true"
   }
  ]
 },
 "empty": {
  "name": "empty",
  "syntax": [
   "empty(value?)",
   "value.empty()"
  ],
  "description": "값에 내용이 없는지 확인합니다. 인수 없이 쓰면 빈 값을 만듭니다.",
  "examples": [
   {
    "input": "empty()",
    "output": null
   },
   {
    "input": "empty(0)",
    "output": "true"
   },
   {
    "input": "empty([])",
    "output": "true"
   },
   {
    "input": "0.empty()",
    "output": "true"
   },
   {
    "input": "[].empty()",
    "output": "true"
   }
  ]
 },
 "length": {
  "name": "length",
  "syntax": [
   "length(value)",
   "value.length()"
  ],
  "description": "텍스트의 글자 수나 리스트의 항목 수를 셉니다.",
  "examples": [
   {
    "input": "length(\"hello\")",
    "output": "5"
   },
   {
    "input": "length([1, 2, 3])",
    "output": "3"
   },
   {
    "input": "\"hello\".length()",
    "output": "5"
   },
   {
    "input": "[1, 2, 3].length()",
    "output": "3"
   }
  ]
 },
 "substring": {
  "name": "substring",
  "syntax": [
   "substring(text, startIndex, endIndex?)",
   "text.substring(startIndex, endIndex?)"
  ],
  "description": "시작 인덱스부터 선택적인 끝 인덱스까지 텍스트를 잘라 냅니다.",
  "examples": [
   {
    "input": "substring(\"Orbit\", 0, 3)",
    "output": "\"Orb\""
   },
   {
    "input": "substring(\"Orbit\", 3)",
    "output": "\"it\""
   },
   {
    "input": "\"Orbit\".substring(0, 3)",
    "output": "\"Orb\""
   },
   {
    "input": "\"Orbit\".substring(3)",
    "output": "\"it\""
   }
  ]
 },
 "contains": {
  "name": "contains",
  "syntax": [
   "contains(value, search)",
   "value.contains(search)"
  ],
  "description": "값에 찾는 텍스트가 들어 있는지 확인합니다.",
  "examples": [
   {
    "input": "contains(\"Orbit\", \"bit\")",
    "output": "true"
   },
   {
    "input": "\"Orbit\".contains(\"bit\")",
    "output": "true"
   }
  ]
 },
 "test": {
  "name": "test",
  "syntax": [
   "test(text, pattern)",
   "text.test(pattern)"
  ],
  "description": "텍스트가 정규 표현식과 맞는지 확인합니다.",
  "examples": [
   {
    "input": "test(\"Orbit\", \"^Orb\")",
    "output": "true"
   },
   {
    "input": "test(\"Orbit\", \"\\d\")",
    "output": "false"
   },
   {
    "input": "\"Orbit\".test(\"^Orb\")",
    "output": "true"
   },
   {
    "input": "\"Orbit\".test(\"\\d\")",
    "output": "false"
   }
  ]
 },
 "match": {
  "name": "match",
  "syntax": [
   "match(text, pattern)",
   "text.match(pattern)"
  ],
  "description": "정규 표현식과 맞는 부분을 모두 리스트로 모읍니다.",
  "examples": [
   {
    "input": "match(\"Orbit Orbit\", \"Orb\")",
    "output": "[\"Orb\", \"Orb\"]"
   },
   {
    "input": "match(\"Orbit 123 Orbit 456\", \"\\d+\")",
    "output": "[\"123\", \"456\"]"
   },
   {
    "input": "\"Orbit Orbit\".match(\"Orb\")",
    "output": "[\"Orb\", \"Orb\"]"
   },
   {
    "input": "\"Orbit 123 Orbit 456\".match(\"\\d+\")",
    "output": "[\"123\", \"456\"]"
   }
  ]
 },
 "replace": {
  "name": "replace",
  "syntax": [
   "replace(text, pattern, replacement?)",
   "text.replace(pattern, replacement?)"
  ],
  "description": "정규 표현식과 처음 맞는 부분을 바꿀 텍스트로 바꿉니다.",
  "examples": [
   {
    "input": "replace(\"Orbit Orbit\", \"O\", \"Arc\")",
    "output": "\"Arcrbit Orbit\""
   },
   {
    "input": "\"Orbit Orbit\".replace(\"O\", \"Arc\")",
    "output": "\"Arcrbit Orbit\""
   }
  ]
 },
 "replaceAll": {
  "name": "replaceAll",
  "syntax": [
   "replaceAll(text, pattern, replacement?)",
   "text.replaceAll(pattern, replacement?)"
  ],
  "description": "정규 표현식과 맞는 부분을 모두 바꿀 텍스트로 바꿉니다.",
  "examples": [
   {
    "input": "replaceAll(\"Orbit Orbit\", \"O\", \"Arc\")",
    "output": "\"Arcrbit Arcrbit\""
   },
   {
    "input": "replaceAll(\"Orbit 123\", \"\\d\", \"\")",
    "output": "\"Orbit\""
   },
   {
    "input": "\"Orbit Orbit\".replaceAll(\"O\", \"Arc\")",
    "output": "\"Arcrbit Arcrbit\""
   },
   {
    "input": "\"Orbit 123\".replaceAll(\"\\d\", \"\")",
    "output": "\"Orbit\""
   }
  ]
 },
 "lower": {
  "name": "lower",
  "syntax": [
   "lower(text)",
   "text.lower()"
  ],
  "description": "텍스트를 소문자로 바꿉니다.",
  "examples": [
   {
    "input": "lower(\"MOSAIC\")",
    "output": "\"mosaic\""
   },
   {
    "input": "\"MOSAIC\".lower()",
    "output": "\"mosaic\""
   }
  ]
 },
 "upper": {
  "name": "upper",
  "syntax": [
   "upper(text)",
   "text.upper()"
  ],
  "description": "텍스트를 대문자로 바꿉니다.",
  "examples": [
   {
    "input": "upper(\"mosaic\")",
    "output": "\"MOSAIC\""
   },
   {
    "input": "\"mosaic\".upper()",
    "output": "\"MOSAIC\""
   }
  ]
 },
 "trim": {
  "name": "trim",
  "syntax": [
   "trim(text)",
   "text.trim()"
  ],
  "description": "텍스트 양 끝의 공백을 지웁니다.",
  "examples": [
   {
    "input": "trim(\"  mosaic  \")",
    "output": "\"mosaic\""
   },
   {
    "input": "\"  mosaic  \".trim()",
    "output": "\"mosaic\""
   }
  ]
 },
 "repeat": {
  "name": "repeat",
  "syntax": [
   "repeat(text, count)",
   "text.repeat(count)"
  ],
  "description": "텍스트를 지정한 횟수만큼 반복합니다.",
  "examples": [
   {
    "input": "repeat(\"0\", 4)",
    "output": "\"0000\""
   },
   {
    "input": "repeat(\"~=\", 10).style(\"blue\")",
    "output": null
   },
   {
    "input": "\"0\".repeat(4)",
    "output": "\"0000\""
   },
   {
    "input": "\"~=\".repeat(10).style(\"blue\")",
    "output": null
   }
  ]
 },
 "padStart": {
  "name": "padStart",
  "syntax": [
   "padStart(text, targetLength, padString)",
   "text.padStart(targetLength, padString)"
  ],
  "description": "텍스트가 지정한 길이가 될 때까지 앞에 채움 문자를 붙입니다.",
  "examples": [
   {
    "input": "padStart(\"A\", 3, \".\")",
    "output": "\"..A\""
   },
   {
    "input": "padStart(123, 5, 0)",
    "output": "\"00123\""
   },
   {
    "input": "\"A\".padStart(3, \".\")",
    "output": "\"..A\""
   },
   {
    "input": "123.padStart(5, 0)",
    "output": "\"00123\""
   }
  ]
 },
 "padEnd": {
  "name": "padEnd",
  "syntax": [
   "padEnd(text, targetLength, padString)",
   "text.padEnd(targetLength, padString)"
  ],
  "description": "텍스트가 지정한 길이가 될 때까지 뒤에 채움 문자를 붙입니다.",
  "examples": [
   {
    "input": "padEnd(\"A\", 3, \".\")",
    "output": "\"A..\""
   },
   {
    "input": "padEnd(123, 5, 0)",
    "output": "\"12300\""
   },
   {
    "input": "\"A\".padEnd(3, \".\")",
    "output": "\"A..\""
   },
   {
    "input": "123.padEnd(5, 0)",
    "output": "\"12300\""
   }
  ]
 },
 "link": {
  "name": "link",
  "syntax": [
   "link(text, url)",
   "text.link(url)"
  ],
  "description": "표시 텍스트에 URL을 연결합니다.",
  "examples": [
   {
    "input": "link(\"Orbit\", \"https://example.com\")",
    "output": null
   },
   {
    "input": "\"Orbit\".link(\"https://example.com\")",
    "output": null
   }
  ]
 },
 "style": {
  "name": "style",
  "syntax": [
   "style(value, styles)",
   "value.style(styles)"
  ],
  "description": "텍스트에 스타일이나 색을 적용합니다. 스타일은 “b”, “u”, “i”, “c”, “s”이고, 색은 gray, brown, orange, yellow, green, blue, purple, pink, red이며 배경색은 “_background”를 붙입니다.",
  "examples": [
   {
    "input": "style(\"Orbit\", \"b\", \"u\")",
    "output": null
   },
   {
    "input": "style(\"Orbit\", \"blue\", \"gray_background\")",
    "output": null
   },
   {
    "input": "\"Orbit\".style(\"b\", \"u\")",
    "output": null
   },
   {
    "input": "\"Orbit\".style(\"blue\", \"blue_background\")",
    "output": null
   }
  ]
 },
 "unstyle": {
  "name": "unstyle",
  "syntax": [
   "unstyle(value, styles?)",
   "value.unstyle(styles?)"
  ],
  "description": "텍스트에서 지정한 스타일을 지웁니다. 아무것도 지정하지 않으면 모든 스타일을 지웁니다.",
  "examples": [
   {
    "input": "unstyle(style(\"Text\", \"b\", \"c\"))",
    "output": null
   },
   {
    "input": "unstyle(style(\"Text\", \"blue\", \"b\"), \"blue\")",
    "output": null
   },
   {
    "input": "style(\"Text\", \"b\", \"c\").unstyle()",
    "output": null
   },
   {
    "input": "style(\"Text\", \"blue\", \"b\").unstyle(\"blue\")",
    "output": null
   }
  ]
 },
 "format": {
  "name": "format",
  "syntax": [
   "format(value)",
   "value.format()"
  ],
  "description": "값을 표시 텍스트로 바꿉니다.",
  "examples": [
   {
    "input": "format(1234)",
    "output": "\"1234\""
   },
   {
    "input": "format(now())",
    "output": null
   },
   {
    "input": "1234.format()",
    "output": "\"1234\""
   },
   {
    "input": "now().format()",
    "output": null
   }
  ]
 },
 "formatNumber": {
  "name": "formatNumber",
  "syntax": [
   "formatNumber(value, format?, precision?)",
   "value.formatNumber(format?, precision?)"
  ],
  "description": "숫자를 텍스트로 서식 지정합니다. 쉼표, 퍼센트, 사람이 읽기 쉬운 형식, 2진/10진 바이트, 지원하는 통화 코드 중에서 고르고, 소수점 자릿수를 0~12로 정할 수 있습니다.",
  "examples": [
   {
    "input": "formatNumber(12.345, \"usd\")",
    "output": "\"$12.35\""
   },
   {
    "input": "formatNumber(12.345, \"usd\", 0)",
    "output": "\"$12\""
   },
   {
    "input": "formatNumber(1234567890, \"commas\")",
    "output": "\"1,234,567,890\""
   },
   {
    "input": "formatNumber(1234567890, \"humanize\")",
    "output": "\"1.2B\""
   },
   {
    "input": "12.345.formatNumber(\"usd\")",
    "output": "\"$12.35\""
   },
   {
    "input": "12.345.formatNumber(\"usd\", 0)",
    "output": "\"$12\""
   },
   {
    "input": "1234567890.formatNumber(\"commas\")",
    "output": "\"1,234,567,890\""
   },
   {
    "input": "1234567890.formatNumber(\"humanize\")",
    "output": "\"1.2B\""
   }
  ]
 },
 "divide": {
  "name": "divide",
  "syntax": [
   "divide(number, number)",
   "number.divide(number)"
  ],
  "description": "첫 번째 숫자를 두 번째 숫자로 나눕니다.",
  "examples": [
   {
    "input": "divide(5, 10)",
    "output": "0.5"
   },
   {
    "input": "5 / 10",
    "output": "0.5"
   },
   {
    "input": "5.divide(10)",
    "output": "0.5"
   },
   {
    "input": "5 / 10",
    "output": "0.5"
   }
  ]
 },
 "min": {
  "name": "min",
  "syntax": [
   "min(list)",
   "list.min()"
  ],
  "description": "주어진 숫자 중 가장 작은 값을 찾습니다.",
  "examples": [
   {
    "input": "min(1, 2, 3)",
    "output": "1"
   },
   {
    "input": "min([1, 2, 3])",
    "output": "1"
   },
   {
    "input": "[1, 2, 3].min()",
    "output": "1"
   }
  ]
 },
 "max": {
  "name": "max",
  "syntax": [
   "max(list)",
   "list.max()"
  ],
  "description": "주어진 숫자 중 가장 큰 값을 찾습니다.",
  "examples": [
   {
    "input": "max(1, 2, 3)",
    "output": "3"
   },
   {
    "input": "max([1, 2, 3])",
    "output": "3"
   },
   {
    "input": "[1, 2, 3].max()",
    "output": "3"
   }
  ]
 },
 "sum": {
  "name": "sum",
  "syntax": [
   "sum(list)",
   "list.sum()"
  ],
  "description": "주어진 숫자를 모두 더합니다.",
  "examples": [
   {
    "input": "sum(1, 2, 3)",
    "output": "6"
   },
   {
    "input": "sum([1, 2, 3], 4, 5)",
    "output": "15"
   },
   {
    "input": "[1, 2, 3].sum()",
    "output": "6"
   },
   {
    "input": "[1, 2, 3].sum(4, 5)",
    "output": "15"
   }
  ]
 },
 "median": {
  "name": "median",
  "syntax": [
   "median(list)",
   "list.median()"
  ],
  "description": "값을 정렬했을 때 가운데 숫자를 찾습니다.",
  "examples": [
   {
    "input": "median(1, 2, 4)",
    "output": "2"
   },
   {
    "input": "median([1, 2, 3], 4)",
    "output": "2.5"
   },
   {
    "input": "[1, 2, 4].median()",
    "output": "2"
   },
   {
    "input": "[1, 2, 3].median(4)",
    "output": "2.5"
   }
  ]
 },
 "mean": {
  "name": "mean",
  "syntax": [
   "mean(list)",
   "list.mean()"
  ],
  "description": "산술 평균을 계산합니다.",
  "examples": [
   {
    "input": "mean(1, 2, 3)",
    "output": "2"
   },
   {
    "input": "mean([1, 2, 3], 4, 5)",
    "output": "3"
   },
   {
    "input": "[1, 2, 3].mean()",
    "output": "2"
   },
   {
    "input": "[1, 2, 3].mean(4, 5)",
    "output": "3"
   }
  ]
 },
 "round": {
  "name": "round",
  "syntax": [
   "round(value, precision)",
   "value.round(precision)"
  ],
  "description": "숫자를 반올림합니다. 자릿수를 지정할 수 있습니다.",
  "examples": [
   {
    "input": "round(1.2345)",
    "output": "1"
   },
   {
    "input": "round(1.2345, 2)",
    "output": "1.23"
   }
  ]
 },
 "toNumber": {
  "name": "toNumber",
  "syntax": [
   "toNumber(value)",
   "value.toNumber()"
  ],
  "description": "바꿀 수 있는 값을 숫자로 바꿉니다.",
  "examples": [
   {
    "input": "toNumber(\"2\")",
    "output": "2"
   },
   {
    "input": "toNumber(now())",
    "output": null
   },
   {
    "input": "toNumber(true)",
    "output": "1"
   },
   {
    "input": "\"2\".toNumber()",
    "output": "2"
   },
   {
    "input": "now().toNumber()",
    "output": null
   },
   {
    "input": "true.toNumber()",
    "output": "1"
   }
  ]
 },
 "now": {
  "name": "now",
  "syntax": [
   "now()"
  ],
  "description": "현재 날짜와 시각을 냅니다.",
  "examples": [
   {
    "input": "now()",
    "output": null
   }
  ]
 },
 "today": {
  "name": "today",
  "syntax": [
   "today()"
  ],
  "description": "시간 없이 오늘 날짜를 냅니다.",
  "examples": [
   {
    "input": "today()",
    "output": null
   }
  ]
 },
 "minute": {
  "name": "minute",
  "syntax": [
   "minute(date)",
   "date.minute()"
  ],
  "description": "분 값을 0~59로 읽습니다.",
  "examples": [
   {
    "input": "minute(parseDate(\"2023-07-10T17:35Z\"))",
    "output": "35"
   },
   {
    "input": "parseDate(\"2023-07-10T17:35Z\").minute()",
    "output": "35"
   }
  ]
 },
 "hour": {
  "name": "hour",
  "syntax": [
   "hour(date)",
   "date.hour()"
  ],
  "description": "시 값을 0~23으로 읽습니다.",
  "examples": [
   {
    "input": "hour(parseDate(\"2023-07-10T17:35Z\"))",
    "output": "17"
   },
   {
    "input": "parseDate(\"2023-07-10T17:35Z\").hour()",
    "output": "17"
   }
  ]
 },
 "day": {
  "name": "day",
  "syntax": [
   "day(date)",
   "date.day()"
  ],
  "description": "요일 번호를 월요일 1부터 일요일 7까지로 읽습니다.",
  "examples": [
   {
    "input": "day(parseDate(\"2023-07-10T17:35Z\"))",
    "output": "1"
   },
   {
    "input": "parseDate(\"2023-07-10T17:35Z\").day()",
    "output": "1"
   }
  ]
 },
 "date": {
  "name": "date",
  "syntax": [
   "date(date)",
   "date.date()"
  ],
  "description": "날짜의 일 값을 1~31로 읽습니다.",
  "examples": [
   {
    "input": "date(parseDate(\"2023-07-10T17:35Z\"))",
    "output": "10"
   },
   {
    "input": "parseDate(\"2023-07-10T17:35Z\").date()",
    "output": "10"
   }
  ]
 },
 "week": {
  "name": "week",
  "syntax": [
   "week(date)",
   "date.week()"
  ],
  "description": "ISO 주 번호를 1~53으로 읽습니다.",
  "examples": [
   {
    "input": "week(parseDate(\"2023-01-02\"))",
    "output": "1"
   },
   {
    "input": "parseDate(\"2023-01-02\").week()",
    "output": "1"
   }
  ]
 },
 "month": {
  "name": "month",
  "syntax": [
   "month(date)",
   "date.month()"
  ],
  "description": "월 번호를 1~12로 읽습니다.",
  "examples": [
   {
    "input": "month(parseDate(\"2023-07-10T17:35Z\"))",
    "output": "7"
   },
   {
    "input": "parseDate(\"2023-07-10T17:35Z\").month()",
    "output": "7"
   }
  ]
 },
 "year": {
  "name": "year",
  "syntax": [
   "year(date)",
   "date.year()"
  ],
  "description": "네 자리 연도를 읽습니다.",
  "examples": [
   {
    "input": "year(now())",
    "output": null
   },
   {
    "input": "now().year()",
    "output": null
   }
  ]
 },
 "dateAdd": {
  "name": "dateAdd",
  "syntax": [
   "dateAdd(date, num, unit)",
   "date.dateAdd(num, unit)"
  ],
  "description": "날짜에 지정한 양과 단위만큼 더해 이후 날짜를 구합니다.",
  "examples": [
   {
    "input": "dateAdd(now(), 1, \"days\")",
    "output": null
   },
   {
    "input": "dateAdd(now(), 2, \"months\")",
    "output": null
   },
   {
    "input": "dateAdd(now(), 3, \"years\")",
    "output": null
   },
   {
    "input": "now().dateAdd(1, \"days\")",
    "output": null
   },
   {
    "input": "now().dateAdd(2, \"months\")",
    "output": null
   },
   {
    "input": "now().dateAdd(3, \"years\")",
    "output": null
   }
  ]
 },
 "dateSubtract": {
  "name": "dateSubtract",
  "syntax": [
   "dateSubtract(date, num, unit)",
   "date.dateSubtract(num, unit)"
  ],
  "description": "날짜에서 지정한 양과 단위만큼 빼 이전 날짜를 구합니다.",
  "examples": [
   {
    "input": "dateSubtract(now(), 1, \"days\")",
    "output": null
   },
   {
    "input": "dateSubtract(now(), 2, \"months\")",
    "output": null
   },
   {
    "input": "dateSubtract(now(), 3, \"years\")",
    "output": null
   },
   {
    "input": "now().dateSubtract(1, \"days\")",
    "output": null
   },
   {
    "input": "now().dateSubtract(2, \"months\")",
    "output": null
   },
   {
    "input": "now().dateSubtract(3, \"years\")",
    "output": null
   }
  ]
 },
 "dateBetween": {
  "name": "dateBetween",
  "syntax": [
   "dateBetween(date, date, unit)",
   "date.dateBetween(date, unit)"
  ],
  "description": "두 날짜 사이의 간격을 지정한 단위로 잽니다.",
  "examples": [
   {
    "input": "dateBetween(now(), parseDate(\"2022-09-07\"), \"days\")",
    "output": null
   },
   {
    "input": "dateBetween(parseDate(\"2030-01-01\"), now(), \"years\")",
    "output": null
   },
   {
    "input": "now().dateBetween(parseDate(\"2022-09-07\"), \"days\")",
    "output": null
   },
   {
    "input": "parseDate(\"2030-01-01\").dateBetween(now(), \"years\")",
    "output": null
   }
  ]
 },
 "dateRange": {
  "name": "dateRange",
  "syntax": [
   "dateRange(start, end)"
  ],
  "description": "시작 값과 끝 값으로 날짜 범위를 만듭니다.",
  "examples": [
   {
    "input": "dateRange(prop(\"From\"), prop(\"To\"))",
    "output": "@September 7, 2022 → September 7, 2023"
   },
   {
    "input": "prop(\"From\").dateRange(prop(\"To\"))",
    "output": "@September 7, 2022 → September 7, 2023"
   }
  ]
 },
 "dateStart": {
  "name": "dateStart",
  "syntax": [
   "dateStart(dateRange)",
   "dateRange.dateStart()"
  ],
  "description": "날짜 범위의 첫 날짜를 가져옵니다.",
  "examples": [
   {
    "input": "dateStart(prop(\"Window\"))",
    "output": "@September 7, 2022"
   },
   {
    "input": "dateBetween(dateStart(prop(\"Window\")), dateEnd(prop(\"Window\")), \"days\")",
    "output": "-365"
   },
   {
    "input": "prop(\"Window\").dateStart()",
    "output": "@September 7, 2022"
   },
   {
    "input": "prop(\"Window\").dateStart().dateBetween(prop(\"Window\").dateEnd(), \"days\")",
    "output": "-365"
   }
  ]
 },
 "dateEnd": {
  "name": "dateEnd",
  "syntax": [
   "dateEnd(dateRange)",
   "dataRange.dateEnd()"
  ],
  "description": "날짜 범위의 마지막 날짜를 가져옵니다.",
  "examples": [
   {
    "input": "dateEnd(prop(\"Window\"))",
    "output": "@September 7, 2023"
   },
   {
    "input": "dateBetween(dateEnd(prop(\"Window\")), dateStart(prop(\"Window\")), \"days\")",
    "output": "365"
   },
   {
    "input": "prop(\"Window\").dateEnd()",
    "output": "@September 7, 2023"
   },
   {
    "input": "prop(\"Window\").dateEnd().dateBetween(prop(\"Window\").dateStart(), \"days\")",
    "output": "365"
   }
  ]
 },
 "timestamp": {
  "name": "timestamp",
  "syntax": [
   "timestamp(date)",
   "date.timestamp()"
  ],
  "description": "현재 날짜 값을 1970-01-01부터의 Unix 밀리초로 바꿉니다.",
  "examples": [
   {
    "input": "timestamp(now())",
    "output": null
   },
   {
    "input": "now().timestamp()",
    "output": null
   }
  ]
 },
 "fromTimestamp": {
  "name": "fromTimestamp",
  "syntax": [
   "fromTimestamp(timestamp)",
   "timestamp.fromTimestamp()"
  ],
  "description": "1970-01-01부터의 Unix 밀리초를 날짜로 바꿉니다.",
  "examples": [
   {
    "input": "fromTimestamp(1689024900000)",
    "output": null
   },
   {
    "input": "1689024900000.fromTimestamp()",
    "output": null
   }
  ]
 },
 "formatDate": {
  "name": "formatDate",
  "syntax": [
   "formatDate(date, format, timezone?)",
   "date.formatDate(format, timezone?)"
  ],
  "description": "날짜를 사용자 지정 형식과 선택적인 시간대로 표시합니다.",
  "examples": [
   {
    "input": "formatDate(now(), \"MMMM D, Y\")",
    "output": null
   },
   {
    "input": "formatDate(now(), \"YYYY-MM-DD HH:mm\")",
    "output": null
   },
   {
    "input": "formatDate(now(), \"h:mm A\", \"UTC+1\")",
    "output": null
   },
   {
    "input": "now().formatDate(\"MMMM D, Y\")",
    "output": null
   },
   {
    "input": "now().formatDate(\"YYYY-MM-DD HH:mm\")",
    "output": null
   },
   {
    "input": "now().formatDate(\"h:mm A\", \"UTC+1\")",
    "output": null
   }
  ]
 },
 "parseDate": {
  "name": "parseDate",
  "syntax": [
   "parseDate(dateText)",
   "dateText.parseDate()"
  ],
  "description": "ISO 8601 날짜 문자열을 읽습니다.",
  "examples": [
   {
    "input": "parseDate(\"2022-01-01\")",
    "output": null
   },
   {
    "input": "parseDate(\"2022-01-01T00:00Z\")",
    "output": null
   },
   {
    "input": "\"2022-01-01\".parseDate()",
    "output": null
   },
   {
    "input": "\"2022-01-01T00:00Z\".parseDate()",
    "output": null
   }
  ]
 },
 "name": {
  "name": "name",
  "syntax": [
   "name(person)",
   "person.name()"
  ],
  "description": "사람의 표시 이름을 가져옵니다.",
  "examples": [
   {
    "input": "name(prop(\"Owner\"))",
    "output": null
   },
   {
    "input": "prop(\"Inventors\").map(name(current)).join(\", \")",
    "output": "\"Katherine Johnson, Alan Turing\""
   },
   {
    "input": "prop(\"Owner\").name()",
    "output": null
   },
   {
    "input": "prop(\"Inventors\").map(current.name()).join(\", \")",
    "output": "\"Katherine Johnson, Alan Turing\""
   }
  ]
 },
 "email": {
  "name": "email",
  "syntax": [
   "email(person)",
   "person.email()"
  ],
  "description": "사람의 이메일 주소를 가져옵니다.",
  "examples": [
   {
    "input": "email(prop(\"Owner\"))",
    "output": null
   },
   {
    "input": "prop(\"Contributors\").map(email(current)).join(\", \")",
    "output": null
   },
   {
    "input": "prop(\"Owner\").email()",
    "output": null
   },
   {
    "input": "prop(\"Contributors\").map(current.email()).join(\", \")",
    "output": null
   }
  ]
 },
 "at": {
  "name": "at",
  "syntax": [
   "at(list, index)",
   "list.at(index)"
  ],
  "description": "리스트에서 지정한 인덱스의 항목을 읽습니다.",
  "examples": [
   {
    "input": "at([1, 2, 3], 1)",
    "output": "2"
   },
   {
    "input": "[1, 2, 3].at(1)",
    "output": "2"
   }
  ]
 },
 "first": {
  "name": "first",
  "syntax": [
   "first(list)",
   "list.first()"
  ],
  "description": "리스트의 첫 항목을 가져옵니다.",
  "examples": [
   {
    "input": "first([1, 2, 3])",
    "output": "1"
   },
   {
    "input": "[1, 2, 3].first()",
    "output": "1"
   },
   {
    "input": "[].first()",
    "output": null
   }
  ]
 },
 "last": {
  "name": "last",
  "syntax": [
   "last(list)",
   "list.last()"
  ],
  "description": "리스트의 마지막 항목을 가져옵니다.",
  "examples": [
   {
    "input": "last([1, 2, 3])",
    "output": "3"
   },
   {
    "input": "[1, 2, 3].last()",
    "output": "3"
   }
  ]
 },
 "slice": {
  "name": "slice",
  "syntax": [
   "slice(list, startIndex, endIndex?)",
   "list.slice(startIndex, endIndex?)"
  ],
  "description": "리스트에서 시작 인덱스부터 선택적인 끝 인덱스까지 잘라 복사합니다.",
  "examples": [
   {
    "input": "slice([1, 2, 3], 1, 2)",
    "output": "[2]"
   },
   {
    "input": "slice([\"a\", \"b\", \"c\"], 1)",
    "output": "[\"b\", \"c\"]"
   },
   {
    "input": "[1, 2, 3].slice(1, 2)",
    "output": "[2]"
   },
   {
    "input": "[\"a\", \"b\", \"c\"].slice(1)",
    "output": "[\"b\", \"c\"]"
   }
  ]
 },
 "splice": {
  "name": "splice",
  "syntax": [
   "splice(list, startIndex, deleteCount?, ...)",
   "list.splice(startIndex, deleteCount?, ...)"
  ],
  "description": "리스트 항목을 지우고 같은 위치에 다른 항목을 넣을 수 있습니다.",
  "examples": [
   {
    "input": "splice([1, 2, 3], 1, 1)",
    "output": "[1, 3]"
   },
   {
    "input": "splice([\"a\", \"b\", \"c\"], 0, 1, \"d\")",
    "output": "[\"d\", \"b\", \"c\"]"
   },
   {
    "input": "[1, 2, 3].splice(1, 1)",
    "output": "[1, 3]"
   },
   {
    "input": "[\"a\", \"b\", \"c\"].splice(0, 1, \"d\")",
    "output": "[\"d\", \"b\", \"c\"]"
   }
  ]
 },
 "concat": {
  "name": "concat",
  "syntax": [
   "concat(list, list2, ...)",
   "list.concat(list2, ...)"
  ],
  "description": "여러 리스트를 하나로 합칩니다.",
  "examples": [
   {
    "input": "concat([1, 2], [3, 4])",
    "output": "[1, 2, 3, 4]"
   },
   {
    "input": "concat([\"a\", \"b\"], [\"c\", \"d\"])",
    "output": "[\"a\", \"b\", \"c\", \"d\"]"
   },
   {
    "input": "[1, 2].concat([3, 4])",
    "output": "[1, 2, 3, 4]"
   },
   {
    "input": "[\"a\", \"b\"].concat([\"c\", \"d\"])",
    "output": "[\"a\", \"b\", \"c\", \"d\"]"
   }
  ]
 },
 "sort": {
  "name": "sort",
  "syntax": [
   "sort(list, expression?)",
   "list.sort(expression?)"
  ],
  "description": "리스트를 정렬합니다. 식을 정렬 기준으로 쓸 수 있습니다.",
  "examples": [
   {
    "input": "sort([3, 1, 2])",
    "output": "[1, 2, 3]"
   },
   {
    "input": "sort([1, 2, 3]).reverse()",
    "output": "[3, 2, 1]"
   },
   {
    "input": "sort([\"Yash\", \"Stephen\", \"Paul\", \"Simon\", \"Ryo\"])",
    "output": "[\"Paul\", \"Ryo\", \"Simon\", \"Stephen\", \"Yash\"]"
   },
   {
    "input": "sort(prop(\"Tasks\"), current.prop(\"Priority\"))",
    "output": null
   },
   {
    "input": "[3, 1, 2].sort()",
    "output": "[1, 2, 3]"
   },
   {
    "input": "prop(\"Tasks\").sort(current.prop(\"Priority\"))",
    "output": null
   }
  ]
 },
 "reverse": {
  "name": "reverse",
  "syntax": [
   "reverse(list)",
   "list.reverse()"
  ],
  "description": "리스트를 거꾸로 된 순서로 돌려줍니다.",
  "examples": [
   {
    "input": "reverse([\"green\", \"eggs\", \"ham\"])",
    "output": "[\"ham\", \"eggs\", \"green\"]"
   },
   {
    "input": "[\"green\", \"eggs\", \"ham\"].reverse()",
    "output": "[\"ham\", \"eggs\", \"green\"]"
   }
  ]
 },
 "join": {
  "name": "join",
  "syntax": [
   "join(list, joiner)",
   "list.join(joiner)"
  ],
  "description": "리스트 값을 구분자로 이어 붙입니다.",
  "examples": [
   {
    "input": "join([\"a\", \"b\", \"c\"], \", \")",
    "output": "\"a, b, c\""
   },
   {
    "input": "join([\"dog\", \"go\"], \"\")",
    "output": "\"doggo\""
   },
   {
    "input": "[\"a\", \"b\", \"c\"].join(\", \")",
    "output": "\"a, b, c\""
   },
   {
    "input": "[\"dog\", \"go\"].join(\"\")",
    "output": "\"doggo\""
   }
  ]
 },
 "split": {
  "name": "split",
  "syntax": [
   "split(text, separator)",
   "text.split(separator)"
  ],
  "description": "텍스트를 구분자로 나눠 리스트로 만듭니다.",
  "examples": [
   {
    "input": "split(\"apple,pear,orange\", \",\")",
    "output": "[\"apple\", \"pear\", \"orange\"]"
   },
   {
    "input": "\"apple,pear,orange\".split(\",\")",
    "output": "[\"apple\", \"pear\", \"orange\"]"
   }
  ]
 },
 "unique": {
  "name": "unique",
  "syntax": [
   "unique(list)",
   "list.unique()"
  ],
  "description": "리스트에서 중복 값을 지웁니다.",
  "examples": [
   {
    "input": "unique([1, 1, 2])",
    "output": "[1, 2]"
   },
   {
    "input": "[1, 1, 2].unique()",
    "output": "[1, 2]"
   }
  ]
 },
 "includes": {
  "name": "includes",
  "syntax": [
   "includes(list, search)",
   "list.includes(search)"
  ],
  "description": "리스트에 값이 들어 있는지 확인합니다.",
  "examples": [
   {
    "input": "includes([\"a\", \"b\", \"c\"], \"b\")",
    "output": "true"
   },
   {
    "input": "includes([1, 2, 3], 4)",
    "output": "false"
   },
   {
    "input": "[\"a\", \"b\", \"c\"].includes(\"b\")",
    "output": "true"
   },
   {
    "input": "[1, 2, 3].includes(4)",
    "output": "false"
   }
  ]
 },
 "find": {
  "name": "find",
  "syntax": [
   "find(list, condition)",
   "list.find(condition)"
  ],
  "description": "조건을 통과하는 첫 리스트 항목을 돌려줍니다.",
  "examples": [
   {
    "input": "find([\"a\", \"b\", \"c\"], current == \"b\")",
    "output": "\"b\""
   },
   {
    "input": "find([1, 2, 3], current > 100)",
    "output": null
   },
   {
    "input": "[\"a\", \"b\", \"c\"].find(current == \"b\")",
    "output": "\"b\""
   },
   {
    "input": "[1, 2, 3].find(current > 100)",
    "output": null
   }
  ]
 },
 "findIndex": {
  "name": "findIndex",
  "syntax": [
   "findIndex(list, condition)",
   "list.findIndex(condition)"
  ],
  "description": "조건을 통과하는 첫 항목의 인덱스를 돌려줍니다.",
  "examples": [
   {
    "input": "findIndex([\"a\", \"b\", \"c\"], current == \"b\")",
    "output": "1"
   },
   {
    "input": "findIndex([1, 2, 3], current > 100)",
    "output": "-1"
   },
   {
    "input": "[\"a\", \"b\", \"c\"].findIndex(current == \"b\")",
    "output": "1"
   },
   {
    "input": "[1, 2, 3].findIndex(current > 100)",
    "output": "-1"
   }
  ]
 },
 "filter": {
  "name": "filter",
  "syntax": [
   "filter(list, condition)",
   "list.filter(condition)"
  ],
  "description": "조건을 통과하는 리스트 항목만 남깁니다.",
  "examples": [
   {
    "input": "filter([1, 2, 3], current > 1)",
    "output": "[2, 3]"
   },
   {
    "input": "filter([\"a\", \"b\", \"c\"], current == \"a\")",
    "output": "[\"a\"]"
   },
   {
    "input": "[1, 2, 3].filter(current > 1)",
    "output": "[2, 3]"
   },
   {
    "input": "[\"a\", \"b\", \"c\"].filter(current == \"a\")",
    "output": "[\"a\"]"
   }
  ]
 },
 "some": {
  "name": "some",
  "syntax": [
   "some(list, expression)",
   "list.some(expression)"
  ],
  "description": "조건을 통과하는 리스트 항목이 하나라도 있는지 확인합니다.",
  "examples": [
   {
    "input": "some([1, 2, 3], current == 2)",
    "output": "true"
   },
   {
    "input": "some([\"a\", \"b\", \"c\"], current.length > 2)",
    "output": "false"
   },
   {
    "input": "[1, 2, 3].some(current == 2)",
    "output": "true"
   },
   {
    "input": "[\"a\", \"b\", \"c\"].some(current.length > 2)",
    "output": "false"
   }
  ]
 },
 "every": {
  "name": "every",
  "syntax": [
   "every(list, condition)",
   "list.every(condition)"
  ],
  "description": "모든 리스트 항목이 조건을 통과하는지 확인합니다.",
  "examples": [
   {
    "input": "every([1, 2, 3], current > 0)",
    "output": "true"
   },
   {
    "input": "every([\"a\", \"b\", \"c\"], current == \"b\")",
    "output": "false"
   },
   {
    "input": "[1, 2, 3].every(current > 0)",
    "output": "true"
   },
   {
    "input": "[\"a\", \"b\", \"c\"].every(current == \"b\")",
    "output": "false"
   }
  ]
 },
 "map": {
  "name": "map",
  "syntax": [
   "map(list, expression)",
   "list.map(expression)"
  ],
  "description": "리스트 항목마다 식을 계산해 결과를 돌려줍니다.",
  "examples": [
   {
    "input": "map([1, 2, 3], current + 1)",
    "output": "[2, 3, 4]"
   },
   {
    "input": "map([1, 2, 3], current + index)",
    "output": "[1, 3, 5]"
   },
   {
    "input": "[1, 2, 3].map(current + 1)",
    "output": "[2, 3, 4]"
   },
   {
    "input": "[1, 2, 3].map(current + index)",
    "output": "[1, 3, 5]"
   }
  ]
 },
 "flat": {
  "name": "flat",
  "syntax": [
   "flat(list, list2?, ...)",
   "list.flat(list2?, ...)"
  ],
  "description": "중첩된 리스트를 한 단계로 펼칩니다.",
  "examples": [
   {
    "input": "flat([1, 2, 3])",
    "output": "[1, 2, 3]"
   },
   {
    "input": "flat([[1, 2], [3, 4]])",
    "output": "[1, 2, 3, 4]"
   },
   {
    "input": "[1, 2, 3].flat()",
    "output": "[1, 2, 3]"
   },
   {
    "input": "[[1, 2], [3, 4]].flat()",
    "output": "[1, 2, 3, 4]"
   }
  ]
 },
 "id": {
  "name": "id",
  "syntax": [
   "id(value?)",
   "value.id()"
  ],
  "description": "페이지나 사람의 ID를 가져옵니다. 값을 주지 않으면 현재 행의 ID를 가져옵니다.",
  "examples": [
   {
    "input": "id()",
    "output": null
   },
   {
    "input": "id(prop(\"Links\").first())",
    "output": null
   },
   {
    "input": "prop(\"Links\").first().id()",
    "output": null
   }
  ]
 },
 "equal": {
  "name": "equal",
  "syntax": [
   "equal(value, value)",
   "value.equal(value)"
  ],
  "description": "두 값이 같은지 확인합니다.",
  "examples": [
   {
    "input": "equal(1, 1)",
    "output": "true"
   },
   {
    "input": "\"a\" == \"b\"",
    "output": "false"
   },
   {
    "input": "1.equal(1)",
    "output": "true"
   },
   {
    "input": "\"a\" == \"b\"",
    "output": "false"
   }
  ]
 },
 "unequal": {
  "name": "unequal",
  "syntax": [
   "unequal(value, value)",
   "value.unequal(value)"
  ],
  "description": "두 값이 다른지 확인합니다.",
  "examples": [
   {
    "input": "unequal(1, 2)",
    "output": "true"
   },
   {
    "input": "\"a\" != \"a\"",
    "output": "false"
   },
   {
    "input": "1.unequal(2)",
    "output": "true"
   },
   {
    "input": "\"a\" != \"a\"",
    "output": "false"
   }
  ]
 },
 "let": {
  "name": "let",
  "syntax": [
   "let(variable, value, expression)",
   "variable.let(value, expression)"
  ],
  "description": "이름 하나에 값을 묶고 그 값으로 식을 계산합니다.",
  "examples": [
   {
    "input": "let(name, \"Margaret Hamilton\", \"Hello, \" + name + \"!\")",
    "output": "\"Hello, Margaret Hamilton!\""
   },
   {
    "input": "let(radius, 4, round(pi() * radius ^ 2))",
    "output": "50"
   },
   {
    "input": "name.let(\"Grace Hopper\", \"Hello, \" + name + \"!\")",
    "output": "\"Hello, Grace Hopper!\""
   },
   {
    "input": "radius.let(4, round(pi() * radius ^ 2))",
    "output": "50"
   }
  ]
 },
 "lets": {
  "name": "lets",
  "syntax": [
   "lets(variable, value, variable2, value2, ..., expression)",
   "variable.lets(value, variable2, value2, ..., expression)"
  ],
  "description": "식을 계산하기 전에 여러 이름에 값을 묶습니다.",
  "examples": [
   {
    "input": "lets(a, \"Hello\", b, \"world\", a + \" \" + b)",
    "output": "\"Hello world\""
   },
   {
    "input": "lets(base, 3, height, 8, base * height / 2)",
    "output": "12"
   }
  ]
 },
 "count": {
  "name": "count",
  "syntax": [
   "count(list, condition)",
   "list.count(condition)"
  ],
  "description": "조건에 맞는 리스트 항목을 셉니다. 조건이 없으면 모든 항목을 셉니다.",
  "examples": [
   {
    "input": "count([1, 2, 3, 4], current % 2 == 0)",
    "output": "2"
   },
   {
    "input": "count([\"a\", \"b\", \"c\"], current == \"d\")",
    "output": "0"
   },
   {
    "input": "[1, 2, 3, 4].count(current % 2 == 0)",
    "output": "2"
   },
   {
    "input": "[\"a\", \"b\", \"c\"].count(current == \"d\")",
    "output": "0"
   }
  ]
 },
 "add": {
  "name": "add",
  "syntax": [
   "add(number, number)",
   "number.add(number)",
   "lhs + rhs"
  ],
  "description": "두 숫자를 더합니다.",
  "examples": [
   {
    "input": "add(5, 10)",
    "output": "15"
   },
   {
    "input": "5 + 10",
    "output": "15"
   }
  ]
 },
 "subtract": {
  "name": "subtract",
  "syntax": [
   "subtract(number, number)",
   "number.subtract(number)",
   "lhs - rhs"
  ],
  "description": "첫 번째 숫자에서 두 번째 숫자를 뺍니다.",
  "examples": [
   {
    "input": "subtract(5, 10)",
    "output": "-5"
   },
   {
    "input": "5 - 10",
    "output": "-5"
   }
  ]
 },
 "multiply": {
  "name": "multiply",
  "syntax": [
   "multiply(number, number)",
   "number.multiply(number)",
   "lhs * rhs"
  ],
  "description": "두 숫자 값을 곱합니다.",
  "examples": [
   {
    "input": "multiply(5, 10)",
    "output": "50"
   },
   {
    "input": "5 * 10",
    "output": "50"
   }
  ]
 },
 "mod": {
  "name": "mod",
  "syntax": [
   "mod(number, number)",
   "number.mod(number)",
   "lhs % rhs"
  ],
  "description": "나눗셈의 나머지를 돌려줍니다.",
  "examples": [
   {
    "input": "mod(5, 10)",
    "output": "5"
   },
   {
    "input": "5 % 10",
    "output": "5"
   }
  ]
 },
 "pow": {
  "name": "pow",
  "syntax": [
   "pow(number, number)",
   "number.pow(number)",
   "lhs ^ rhs"
  ],
  "description": "밑 숫자를 거듭제곱합니다.",
  "examples": [
   {
    "input": "pow(5, 10)",
    "output": "9765625"
   },
   {
    "input": "5 ^ 10",
    "output": "9765625"
   }
  ]
 },
 "abs": {
  "name": "abs",
  "syntax": [
   "abs(number)",
   "number.abs()"
  ],
  "description": "부호를 뺀 숫자의 크기를 돌려줍니다.",
  "examples": [
   {
    "input": "abs(10)",
    "output": "10"
   },
   {
    "input": "abs(-10)",
    "output": "10"
   }
  ]
 },
 "ceil": {
  "name": "ceil",
  "syntax": [
   "ceil(number)",
   "number.ceil()"
  ],
  "description": "다음 정수로 올림합니다.",
  "examples": [
   {
    "input": "ceil(0.4)",
    "output": "1"
   },
   {
    "input": "ceil(-0.6)",
    "output": "0"
   }
  ]
 },
 "floor": {
  "name": "floor",
  "syntax": [
   "floor(number)",
   "number.floor()"
  ],
  "description": "이전 정수로 내림합니다.",
  "examples": [
   {
    "input": "floor(0.4)",
    "output": "0"
   },
   {
    "input": "floor(-0.6)",
    "output": "-1"
   }
  ]
 },
 "sqrt": {
  "name": "sqrt",
  "syntax": [
   "sqrt(number)",
   "number.sqrt()"
  ],
  "description": "양의 제곱근을 계산합니다.",
  "examples": [
   {
    "input": "sqrt(4)",
    "output": "2"
   },
   {
    "input": "sqrt(7)",
    "output": "2.6457513110645907"
   }
  ]
 },
 "cbrt": {
  "name": "cbrt",
  "syntax": [
   "cbrt(number)",
   "number.cbrt()"
  ],
  "description": "세제곱근을 계산합니다.",
  "examples": [
   {
    "input": "cbrt(9)",
    "output": "2.080083823051904"
   },
   {
    "input": "cbrt(64)",
    "output": "4"
   }
  ]
 },
 "exp": {
  "name": "exp",
  "syntax": [
   "exp(number)",
   "number.exp()"
  ],
  "description": "e를 주어진 수만큼 거듭제곱합니다.",
  "examples": [
   {
    "input": "exp(1)",
    "output": "2.718281828459045"
   },
   {
    "input": "exp(-1)",
    "output": "0.36787944117144233"
   }
  ]
 },
 "ln": {
  "name": "ln",
  "syntax": [
   "ln(number)",
   "number.ln()"
  ],
  "description": "자연로그를 계산합니다.",
  "examples": [
   {
    "input": "ln(2.718281828459045)",
    "output": "1"
   },
   {
    "input": "ln(10)",
    "output": "2.302585092994046"
   }
  ]
 },
 "log10": {
  "name": "log10",
  "syntax": [
   "log10(number)",
   "number.log10()"
  ],
  "description": "밑이 10인 로그를 계산합니다.",
  "examples": [
   {
    "input": "log10(10)",
    "output": "1"
   },
   {
    "input": "log10(100000)",
    "output": "5"
   }
  ]
 },
 "log2": {
  "name": "log2",
  "syntax": [
   "log2(number)",
   "number.log2()"
  ],
  "description": "밑이 2인 로그를 계산합니다.",
  "examples": [
   {
    "input": "log2(4)",
    "output": "2"
   },
   {
    "input": "log2(1024)",
    "output": "10"
   }
  ]
 },
 "sign": {
  "name": "sign",
  "syntax": [
   "sign(number)",
   "number.sign()"
  ],
  "description": "양수면 1, 음수면 -1, 0이면 0을 돌려줍니다.",
  "examples": [
   {
    "input": "sign(-10)",
    "output": "-1"
   },
   {
    "input": "sign(10)",
    "output": "1"
   }
  ]
 },
 "pi": {
  "name": "pi",
  "syntax": [
   "pi()"
  ],
  "description": "원주율 π를 냅니다.",
  "examples": [
   {
    "input": "pi()",
    "output": "3.141592653589793"
   }
  ]
 },
 "e": {
  "name": "e",
  "syntax": [
   "e()"
  ],
  "description": "오일러 수 e를 냅니다.",
  "examples": [
   {
    "input": "e()",
    "output": "2.718281828459045"
   }
  ]
 }
};

export const BUILTIN_DOCS: FormulaBuiltinDoc[] = [
 {
  "symbol": "not",
  "type": "checkbox",
  "description": "불리언 값을 반대로 바꿉니다.",
  "examples": [
   {
    "input": "not true",
    "output": "false"
   },
   {
    "input": "!(2 > 3)",
    "output": "true"
   }
  ]
 },
 {
  "symbol": "true",
  "type": "checkbox",
  "description": "참을 나타내는 리터럴 값입니다.",
  "examples": [
   {
    "input": "true",
    "output": "true"
   }
  ]
 },
 {
  "symbol": "false",
  "type": "checkbox",
  "description": "거짓을 나타내는 리터럴 값입니다.",
  "examples": [
   {
    "input": "false",
    "output": "false"
   }
  ]
 },
 {
  "symbol": "*",
  "type": "number",
  "description": "두 숫자 값을 곱합니다.",
  "examples": [
   {
    "input": "3 * 2",
    "output": "6"
   },
   {
    "input": "multiply(-1, 2)",
    "output": "-2"
   }
  ]
 },
 {
  "symbol": "/",
  "type": "number",
  "description": "한 숫자 값을 다른 숫자 값으로 나눕니다.",
  "examples": [
   {
    "input": "6 / 3",
    "output": "2"
   },
   {
    "input": "divide(6, 3)",
    "output": "2"
   }
  ]
 },
 {
  "symbol": "+",
  "type": "number",
  "description": "두 값을 더합니다.",
  "examples": [
   {
    "input": "2 + 3",
    "output": "5"
   },
   {
    "input": "\"Hello \" + \"world\"",
    "output": "\"Hello world\""
   }
  ]
 },
 {
  "symbol": "-",
  "type": "number",
  "description": "한 숫자에서 다른 숫자를 뺍니다.",
  "examples": [
   {
    "input": "5 - 3",
    "output": "2"
   },
   {
    "input": "subtract(5, 3)",
    "output": "2"
   }
  ]
 },
 {
  "symbol": ">",
  "type": "checkbox",
  "description": "왼쪽 값이 더 큰지 확인합니다.",
  "examples": [
   {
    "input": "3 > 2",
    "output": "true"
   }
  ]
 },
 {
  "symbol": ">=",
  "type": "checkbox",
  "description": "왼쪽 값이 오른쪽 값 이상인지 확인합니다.",
  "examples": [
   {
    "input": "3 >= 3",
    "output": "true"
   }
  ]
 },
 {
  "symbol": "<",
  "type": "checkbox",
  "description": "왼쪽 값이 더 작은지 확인합니다.",
  "examples": [
   {
    "input": "2 < 3",
    "output": "true"
   }
  ]
 },
 {
  "symbol": "<=",
  "type": "checkbox",
  "description": "왼쪽 값이 오른쪽 값 이하인지 확인합니다.",
  "examples": [
   {
    "input": "2 <= 2",
    "output": "true"
   }
  ]
 },
 {
  "symbol": "==",
  "type": "checkbox",
  "description": "두 값이 같은지 확인합니다.",
  "examples": [
   {
    "input": "1 == 1",
    "output": "true"
   },
   {
    "input": "\"a\" == \"b\"",
    "output": "false"
   }
  ]
 },
 {
  "symbol": "!=",
  "type": "checkbox",
  "description": "두 값이 다른지 확인합니다.",
  "examples": [
   {
    "input": "1 != 2",
    "output": "true"
   },
   {
    "input": "\"a\" != \"a\"",
    "output": "false"
   }
  ]
 },
 {
  "symbol": "%",
  "type": "number",
  "description": "나눗셈의 나머지를 돌려줍니다.",
  "examples": [
   {
    "input": "7 % 3",
    "output": "1"
   },
   {
    "input": "mod(7, 3)",
    "output": "1"
   }
  ]
 },
 {
  "symbol": "^",
  "type": "number",
  "description": "숫자 밑을 지수만큼 거듭제곱합니다.",
  "examples": [
   {
    "input": "2 ^ 3",
    "output": "8"
   },
   {
    "input": "pow(2, 3)",
    "output": "8"
   }
  ]
 },
 {
  "symbol": "and",
  "type": "checkbox",
  "description": "조건을 논리 AND로 묶습니다.",
  "examples": [
   {
    "input": "true and false",
    "output": "false"
   },
   {
    "input": "3 > 2 and 2 > 3",
    "output": "false"
   }
  ]
 },
 {
  "symbol": "or",
  "type": "checkbox",
  "description": "조건을 논리 OR로 묶습니다.",
  "examples": [
   {
    "input": "A boolean result.",
    "output": "true"
   },
   {
    "input": "3 > 2 or 2 > 3",
    "output": "true"
   }
  ]
 },
 {
  "symbol": "?",
  "type": "unknown",
  "description": "참이면 첫 번째 분기를, 아니면 두 번째 분기를 고릅니다.",
  "examples": [
   {
    "input": "true ? 1 : 2",
    "output": "1"
   }
  ]
 }
];
