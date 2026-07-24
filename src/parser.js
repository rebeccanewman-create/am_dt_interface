import { toNumber } from './utils.js';

export function parseCSVText(text) {
  return parseDelimitedText(text);
}

export function parseJSONText(text) {
  const json = JSON.parse(text);

  if (Array.isArray(json)) {
    return {
      metadata: {},
      columns: Object.keys(json[0] ?? {}),
      rows: json,
      derived: {},
      units: {}
    };
  }

  const rows = json.rows ?? json.data ?? [];

  return {
    metadata: json.metadata ?? {},
    columns: Object.keys(rows[0] ?? {}),
    rows,
    derived: {},
    units: json.units ?? {}
  };
}

function parseDelimitedText(text) {
  const rawLines = text
    .split(/\r?\n/)
    .filter(line => line.trim().length > 0);

  if (!rawLines.length) {
    throw new Error('The file is empty.');
  }

  const delimiter = detectDelimiter(rawLines);
  const parsedLines = rawLines.map(line => parseLine(line, delimiter));

  console.log('TXT/CSV delimiter:', delimiter);
  console.log('First parsed lines:', parsedLines.slice(0, 5));

  const specialHeader = detectChannelCoordinateHeader(parsedLines);

  if (specialHeader) {
    return parseChannelCoordinateTable(rawLines, parsedLines, delimiter, specialHeader);
  }

  return parseGeneralNumericTable(rawLines, parsedLines, delimiter);
}

function detectDelimiter(lines) {
  const sample = lines.slice(0, 10).join('\n');

  if (sample.includes('\t')) return 'tab';
  if (sample.includes(',')) return 'comma';
  if (sample.includes(';')) return 'semicolon';

  return 'whitespace';
}

function parseLine(line, delimiter) {
  if (delimiter === 'tab') {
    return line.split('\t').map(cell => cleanCell(cell));
  }

  if (delimiter === 'comma') {
    return parseSeparatedLine(line, ',');
  }

  if (delimiter === 'semicolon') {
    return parseSeparatedLine(line, ';');
  }

  return line.trim().split(/\s+/).map(cell => cleanCell(cell));
}

function parseSeparatedLine(line, separator) {
  const cells = [];
  let current = '';
  let quoted = false;

  for (let i = 0; i < line.length; i++) {
    const char = line[i];

    if (char === '"') {
      quoted = !quoted;
    } else if (char === separator && !quoted) {
      cells.push(cleanCell(current));
      current = '';
    } else {
      current += char;
    }
  }

  cells.push(cleanCell(current));

  return cells;
}

function cleanCell(value) {
  return String(value)
    .replace(/^\uFEFF/, '')
    .trim()
    .replace(/^"|"$/g, '');
}

function detectChannelCoordinateHeader(parsedLines) {
  for (let i = 0; i < parsedLines.length - 3; i++) {
    const row0 = parsedLines[i];
    const row1 = parsedLines[i + 1];
    const row2 = parsedLines[i + 2];
    const row3 = parsedLines[i + 3];

    const hasChannels = row0.some(cell => /^CH\d+$/i.test(cell));
    const hasCoordinates =
      row1.includes('X') &&
      row1.includes('Y') &&
      (row1.includes('Z') || row1.includes('LTZ'));

    const hasUnits = row2.some(cell => cell.toLowerCase() === 'mm');
    const hasNumericData = row3.filter(cell => toNumber(cell) !== null).length >= 3;

    if (hasChannels && hasCoordinates && hasUnits && hasNumericData) {
      return {
        channelIndex: i,
        headerIndex: i + 1,
        unitIndex: i + 2,
        dataStartIndex: i + 3
      };
    }
  }

  return null;
}

function parseChannelCoordinateTable(rawLines, parsedLines, delimiter, headerInfo) {
  const channelCells = parsedLines[headerInfo.channelIndex];
  const headerCells = parsedLines[headerInfo.headerIndex];
  const unitCells = parsedLines[headerInfo.unitIndex];

  const columns = makeUniqueColumns(headerCells.filter(Boolean));

  const metadata = {
    'Detected Data Type': 'Spatial measurement table',
    'Coordinate Columns': columns.join(', ')
  };

  const units = {};

  columns.forEach((column, index) => {
    if (unitCells[index]) {
      units[column] = unitCells[index];
    }

    if (channelCells[index]) {
      metadata[`Channel for ${column}`] = channelCells[index];
    }
  });

  const rows = rawLines
    .slice(headerInfo.dataStartIndex)
    .map(line => {
      const cells = parseLine(line, delimiter);
      const row = {};

      columns.forEach((column, index) => {
        const raw = cells[index] ?? '';
        const num = toNumber(raw);

        row[column] = num ?? raw;
      });

      return row;
    })
    .filter(row =>
      Object.values(row).some(value => value !== '' && value !== null && value !== undefined)
    );

  if (!rows.length) {
    throw new Error('The spatial TXT header was found, but no numeric rows were found.');
  }

  const derived = {
    columns: []
  };

  return {
    metadata,
    columns,
    rows,
    derived,
    units,
    spatial: {
      type: 'pointCloud',
      xColumn: 'X',
      yColumn: 'Y',
      zColumn: columns.includes('LTZ') ? 'LTZ' : 'Z',
      valueColumn: columns.includes('P') ? 'P' : columns[3] || null
    }
  };
}

function parseGeneralNumericTable(rawLines, parsedLines, delimiter) {
  let headerIndex = -1;

  for (let i = 0; i < parsedLines.length - 1; i++) {
    const header = parsedLines[i].filter(Boolean);
    const next = parsedLines[i + 1];

    const headerHasText = header.some(cell => toNumber(cell) === null);
    const nextHasNumbers = next.filter(cell => toNumber(cell) !== null).length >= 2;

    if (header.length >= 2 && headerHasText && nextHasNumbers) {
      headerIndex = i;
      break;
    }
  }

  if (headerIndex === -1) {
    throw new Error('Could not find a numeric table in this TXT/CSV file.');
  }

  const columns = makeUniqueColumns(parsedLines[headerIndex].filter(Boolean));

  const rows = rawLines
    .slice(headerIndex + 1)
    .map(line => {
      const cells = parseLine(line, delimiter);
      const row = {};

      columns.forEach((column, index) => {
        const raw = cells[index] ?? '';
        const num = toNumber(raw);

        row[column] = num ?? raw;
      });

      return row;
    })
    .filter(row =>
      Object.values(row).some(value => value !== '' && value !== null && value !== undefined)
    );

  if (!rows.length) {
    throw new Error('A header row was found, but no data rows were found below it.');
  }

  return {
    metadata: {},
    columns,
    rows,
    derived: {
      columns: []
    },
    units: {}
  };
}

function makeUniqueColumns(columns) {
  const seen = {};

  return columns.map((column, index) => {
    const clean = column || `Column ${index + 1}`;

    if (!seen[clean]) {
      seen[clean] = 1;
      return clean;
    }

    seen[clean] += 1;
    return `${clean} ${seen[clean]}`;
  });
}