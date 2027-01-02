import React from 'react';

export interface TableProps extends React.TableHTMLAttributes<HTMLTableElement> {
  wrapperClassName?: string;
  regionLabel?: string;
}

export function Table({
  children,
  className = '',
  wrapperClassName = '',
  regionLabel = 'Data table',
  ...rest
}: TableProps) {
  return (
    <div
      role="region"
      aria-label={regionLabel}
      tabIndex={0}
      className={`relative w-full overflow-x-auto border-t border-b border-ink bg-surface ${wrapperClassName}`.trim()}
    >
      <table
        className={`w-full border-collapse text-left font-sans text-body text-ink ${className}`.trim()}
        {...rest}
      >
        {children}
      </table>
    </div>
  );
}

export function TableCaption({
  children,
  srOnly = false,
  className = '',
}: {
  children: React.ReactNode;
  srOnly?: boolean;
  className?: string;
}) {
  return (
    <caption
      className={
        srOnly
          ? 'sr-only'
          : `text-left font-mono text-meta text-ink-70 px-4 py-3 border-b border-rule ${className}`.trim()
      }
    >
      {children}
    </caption>
  );
}

export function TableHead({
  children,
  className = '',
}: {
  children: React.ReactNode;
  className?: string;
}) {
  return <thead className={`border-b border-ink ${className}`.trim()}>{children}</thead>;
}

export function TableBody({
  children,
  className = '',
}: {
  children: React.ReactNode;
  className?: string;
}) {
  return <tbody className={`divide-y divide-rule ${className}`.trim()}>{children}</tbody>;
}

export interface TableRowProps extends React.HTMLAttributes<HTMLTableRowElement> {
  interactive?: boolean;
}

export function TableRow({
  children,
  interactive = false,
  className = '',
  ...rest
}: TableRowProps) {
  return (
    <tr
      className={`min-h-[44px] ${interactive ? 'cursor-pointer transition-colors duration-state ease-ui hover:bg-paper' : ''} ${className}`.trim()}
      {...rest}
    >
      {children}
    </tr>
  );
}

export interface TableHeaderCellProps extends React.ThHTMLAttributes<HTMLTableCellElement> {
  numeric?: boolean;
}

export function TableHeaderCell({
  children,
  scope = 'col',
  numeric = false,
  className = '',
  ...rest
}: TableHeaderCellProps) {
  return (
    <th
      scope={scope}
      className={`font-mono text-micro font-medium text-ink-70 px-4 py-3 whitespace-nowrap ${numeric ? 'text-right' : 'text-left'} ${className}`.trim()}
      {...rest}
    >
      {children}
    </th>
  );
}

export interface TableCellProps extends React.TdHTMLAttributes<HTMLTableCellElement> {
  numeric?: boolean;
  mono?: boolean;
}

export function TableCell({
  children,
  numeric = false,
  mono = false,
  className = '',
  ...rest
}: TableCellProps) {
  return (
    <td
      className={`px-4 py-3 min-h-[44px] align-middle ${numeric ? 'text-right font-mono text-meta text-ink-70' : mono ? 'font-mono text-meta text-ink' : 'text-body text-ink'} ${className}`.trim()}
      {...rest}
    >
      {children}
    </td>
  );
}

export default Table;
