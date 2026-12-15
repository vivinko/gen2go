from django_hosts import patterns, host

host_patterns = patterns('',
    host(r'console', 'console.urls', name='console'),
    host(r'apps', 'apps.urls', name='apps'),
)
