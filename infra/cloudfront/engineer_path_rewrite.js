// Article and series ids the build writes a pre-rendered share page for (series
// ids come from the same slugify). Keep these in step with
// scripts/articles_core/share_pages.py; tests check that they are.
var ARTICLE_ID_PATTERN = /^[a-z0-9]+(?:-[a-z0-9]+)*$/;
var ARTICLE_ID_MAX_LENGTH = 200;

// Returns the parameter's only value, or null when it is missing or repeated.
function singleQueryValue(querystring, key) {
  if (!Object.prototype.hasOwnProperty.call(querystring, key)) {
    return null;
  }
  var entry = querystring[key];
  if (!entry || (entry.multiValue && entry.multiValue.length > 1)) {
    return null;
  }
  return typeof entry.value === 'string' ? entry.value : null;
}

// Maps article.html?id=<id>&lang=<lang> to the build's pre-rendered copy at
// <prefix>/article/<lang>/<id>.html, whose <head> carries that article's
// link-preview tags for crawlers that do not run JavaScript. lang defaults
// to 'en' like articles.js. Anything else returns null and the request stays
// on the shared article.html, which renders the same page in the browser.
function articlePageUri(prefix, querystring) {
  var query = querystring && typeof querystring === 'object' ? querystring : {};
  var id = singleQueryValue(query, 'id');
  var lang = Object.prototype.hasOwnProperty.call(query, 'lang') ? singleQueryValue(query, 'lang') : 'en';

  if (id === null || id.length > ARTICLE_ID_MAX_LENGTH || !ARTICLE_ID_PATTERN.test(id)) {
    return null;
  }
  if (lang !== 'en' && lang !== 'zh') {
    return null;
  }
  return prefix + '/article/' + lang + '/' + id + '.html';
}

// Maps articles.html?series=<id> to the build's pre-rendered copy at
// <prefix>/series/<variant>/<id>.html, whose <head> carries that series'
// link-preview tags. The variant is 'all' without lang (the list shows both
// languages, as in articles.js), or 'en'/'zh' for lang=en/zh; other
// parameters (category, tag, ...) do not matter. Anything else returns null
// and the request stays on the shared articles.html.
function seriesPageUri(prefix, querystring) {
  var query = querystring && typeof querystring === 'object' ? querystring : {};
  var series = singleQueryValue(query, 'series');
  var variant = 'all';

  if (Object.prototype.hasOwnProperty.call(query, 'lang')) {
    variant = singleQueryValue(query, 'lang');
    if (variant !== 'en' && variant !== 'zh') {
      return null;
    }
  }
  if (series === null || series.length > ARTICLE_ID_MAX_LENGTH || !ARTICLE_ID_PATTERN.test(series)) {
    return null;
  }
  return prefix + '/series/' + variant + '/' + series + '.html';
}

function handler(event) {
  var request = event.request;
  var uri = request.uri;

  // The engineering site objects live under the /engineer/ prefix in the S3
  // bucket (e.g. engineer/index.html, engineer/projects.html). Keeping the
  // /engineer/ prefix in the URI means the CloudFront cache key for
  // /engineer/<path> stays distinct from the default behavior's cache key
  // for /<path>, preventing cross-contamination between the main site and
  // engineering site through the shared AWS-managed cache policy.
  //
  // This function resolves directory-style requests to their index.html
  // object, matching what the default behavior's default_root_object
  // setting does for "/", and serves an article's or series' pre-rendered
  // copy for /engineer/article.html and /engineer/articles.html without
  // changing the viewer's URL.
  if (uri === '/engineer') {
    request.uri = '/engineer/index.html';
  } else if (uri.endsWith('/')) {
    request.uri += 'index.html';
  } else if (uri === '/engineer/article.html') {
    var articleUri = articlePageUri('/engineer', request.querystring);
    if (articleUri) {
      request.uri = articleUri;
    }
  } else if (uri === '/engineer/articles.html') {
    var seriesUri = seriesPageUri('/engineer', request.querystring);
    if (seriesUri) {
      request.uri = seriesUri;
    }
  }

  return request;
}
