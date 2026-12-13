ARG PHP_VERSION=8.6
FROM php:${PHP_VERSION}-cli-trixie

RUN apt-get update \
    && apt-get install -y --no-install-recommends git unzip libicu-dev libzip-dev libonig-dev \
    && docker-php-ext-install intl mbstring pdo_mysql zip bcmath pcntl \
    && rm -rf /var/lib/apt/lists/*

COPY --from=composer:2 /usr/bin/composer /usr/bin/composer

ARG UID=1000
ARG GID=1000
# -o: the IDs may already be taken in the image (CI runners use their own).
RUN groupadd -o -g ${GID} app && useradd -o -u ${UID} -g app -m app

USER app
WORKDIR /project/admin
