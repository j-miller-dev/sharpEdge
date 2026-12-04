# Production image for Coolify. One image, two roles: web (default) and scheduler.
FROM serversideup/php:8.3-fpm-nginx

USER root
WORKDIR /var/www/html
COPY --chown=www-data:www-data . .
USER www-data
RUN composer install --no-dev --no-interaction --prefer-dist --optimize-autoloader --no-scripts \
    && php artisan package:discover --ansi
