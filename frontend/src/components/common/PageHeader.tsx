import { PageIcon } from './PageIcon'

interface PageHeaderProps {
  title: string
  breadcrumb: string[]
  description?: string
  /** Icon for routes that aren't sidebar destinations; sidebar pages always use their nav icon. */
  icon?: string
}

export function PageHeader({ title, breadcrumb, description, icon }: PageHeaderProps) {
  return (
    <div className="page-header">
      <nav aria-label="breadcrumb">
        <ol className="breadcrumb">
          {breadcrumb.map((crumb, index) => {
            const isLast = index === breadcrumb.length - 1
            return (
              <li
                key={`${crumb}-${index}`}
                className={`breadcrumb-item${isLast ? ' active' : ''}`}
                aria-current={isLast ? 'page' : undefined}
              >
                {crumb}
              </li>
            )
          })}
        </ol>
      </nav>
      <h1 className="page-header__title nx-page-title">
        <PageIcon fallbackIcon={icon} />
        <span className="nx-page-title__text">{title}</span>
      </h1>
      {description && <p className="page-header__description">{description}</p>}
    </div>
  )
}
