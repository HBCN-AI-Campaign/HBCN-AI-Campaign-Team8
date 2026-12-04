/**
 * Program-owned names of the case form's jurisdiction options (CASE_JURISDICTIONS) and
 * their common written forms. A country or region at this level identifies no party, and
 * the assistant needs it to read a governing-law clause. Only a whole detected entity
 * equal to one of these stays visible: addresses, cities, courts and company names that
 * contain them keep their full masks. Never extend this from configuration or user text.
 */
export const PUBLIC_JURISDICTION_NAMES = Object.freeze([
  // CN
  '中国', '中國', '中国内地', '中國內地', '内地', '內地', '中国大陆', '中國大陸', '中华人民共和国', '中華人民共和國',
  'china', 'mainland china', 'prc', "people's republic of china", "the people's republic of china",
  // HK
  '香港', '中国香港', '中國香港', '香港特区', '香港特區', '香港地区', '香港地區', '香港特别行政区', '香港特別行政區',
  '中国香港特别行政区', '中國香港特別行政區', '中华人民共和国香港特别行政区', '中華人民共和國香港特別行政區',
  'hong kong', 'hong kong sar', 'hong kong special administrative region',
  // MO
  '澳门', '澳門', '中国澳门', '中國澳門', '澳门特区', '澳門特區', '澳门地区', '澳門地區', '澳门特别行政区', '澳門特別行政區',
  'macao', 'macau', 'macao sar',
  // TW
  '台湾', '台灣', '臺灣', '中国台湾', '中國台灣', '台湾地区', '台灣地區', '中国台湾地区', '中國台灣地區', 'taiwan',
  // SG, GB, US
  '新加坡', 'singapore', 'republic of singapore',
  '英国', '英國', '英格兰', '英格蘭', '英格兰及威尔士', '英格蘭及威爾士', '英格兰和威尔士', '威尔士', '威爾士',
  'united kingdom', 'uk', 'england', 'wales', 'england and wales',
  '美国', '美國', 'united states', 'united states of america', 'usa',
  // AU, CA, NZ, JP, KR, DE, FR, CH
  '澳大利亚', '澳洲', 'australia', '加拿大', 'canada', '新西兰', '新西蘭', '紐西蘭', 'new zealand',
  '日本', 'japan', '韩国', '韓國', 'korea', 'south korea', 'republic of korea',
  '德国', '德國', 'germany', '法国', '法國', 'france', '瑞士', 'switzerland',
  // VG, KY, BM
  '英属维尔京群岛', '英屬維爾京群島', 'british virgin islands', 'bvi', '开曼群岛', '開曼群島', 'cayman islands', '百慕大', 'bermuda',
] as const);
